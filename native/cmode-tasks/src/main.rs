//! Native port of `cmode tasks` (modules/home/scripts/cmode.py, TasksApp). Same input, same
//! screen: ~/.claude/tasks/<CMODE_SESSION_ID>/*.json, sorted in_progress, blocked, pending,
//! completed. Keys: j/k or arrows select, Enter opens the detail card, r refreshes, q quits.
use crossterm::{
    cursor, event::{self, Event, KeyCode, KeyModifiers}, execute, queue,
    style::{Color, Print, ResetColor, SetBackgroundColor, SetForegroundColor},
    terminal::{self, ClearType},
};
use serde_json::Value;
use std::{
    env, fs, io::{self, Write}, path::{Path, PathBuf}, process::Command,
    time::{Duration, SystemTime, UNIX_EPOCH},
};

const DIM: Color = Color::Rgb { r: 0x5b, g: 0x6b, b: 0x7c };
const EDGE: Color = Color::Rgb { r: 0x1b, g: 0x27, b: 0x33 };
const TEXT: Color = Color::Rgb { r: 0xc6, g: 0xd4, b: 0xe1 };
const CYAN: Color = Color::Rgb { r: 0x38, g: 0xbd, b: 0xf8 };
const OK: Color = Color::Rgb { r: 0x50, g: 0xfa, b: 0x7b };
const WARN: Color = Color::Rgb { r: 0xf1, g: 0xfa, b: 0x8c };
const PANEL: Color = Color::Rgb { r: 0x0d, g: 0x13, b: 0x19 };
const POLL: Duration = Duration::from_millis(1500);

struct Task { id: i64, status: String, subject: String, description: String, blocked_by: Vec<String> }

fn home() -> PathBuf { env::var_os("HOME").map(PathBuf::from).unwrap_or_default() }
fn runtime_dir() -> PathBuf { env::var_os("XDG_RUNTIME_DIR").map(PathBuf::from).unwrap_or("/tmp".into()) }
fn session_id() -> String {
    let s = env::var("CMODE_SESSION_ID").unwrap_or_default();
    Path::new(&s).file_name().map(|n| n.to_string_lossy().into()).unwrap_or_default()
}

/// Claude Code keeps tasks in ~/.claude/tasks/<session-id>/; never guess another session's.
fn task_dir() -> Option<PathBuf> {
    let sid = session_id();
    let d = home().join(".claude/tasks").join(sid.as_str());
    (!sid.is_empty() && d.is_dir()).then_some(d)
}

fn no_tasks_msg() -> &'static str {
    if env::var("CMODE_SESSION_ID").map_or(true, |s| s.is_empty()) {
        "no session id, run /rapid or claude-mode again"
    } else { "no tasks in this session" }
}

/// Run a command to completion, output captured; "" when it is missing or fails.
fn run(cmd: &[&str]) -> String {
    Command::new(cmd[0]).args(&cmd[1..]).output().ok()
        .map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string()).unwrap_or_default()
}

/// Whether this pane runs in the cmode-dash OS window (not docked beside the chat).
fn in_dash() -> bool {
    let win = env::var("KITTY_WINDOW_ID").unwrap_or_default();
    if win.is_empty() { return false }
    serde_json::from_str::<Value>(&run(&["kitten", "@", "ls", "--match", &format!("id:{win}")])).ok()
        .and_then(|v| v.get(0)?.get("wm_class")?.as_str().map(|c| c == "cmode-dash")).unwrap_or(false)
}

/// window_id, not id: for tabs `id:` is the tab id, which is not the window id.
fn tab_match() -> String { format!("window_id:{}", env::var("KITTY_WINDOW_ID").unwrap_or_default()) }

fn rank(s: &str) -> u8 { match s { "in_progress" => 0, "blocked" => 1, "pending" => 2, "completed" => 3, _ => 9 } }

fn load_tasks(dir: &Path) -> Vec<Task> {
    let mut v: Vec<Task> = fs::read_dir(dir).into_iter().flatten().flatten()
        .filter(|e| e.path().extension().is_some_and(|x| x == "json"))
        .filter_map(|e| serde_json::from_str::<Value>(&fs::read_to_string(e.path()).ok()?).ok())
        .filter_map(|d| {
            let subject = d.get("subject")?.as_str().filter(|s| !s.is_empty())?.to_string();
            let status = d.get("status").and_then(Value::as_str).unwrap_or("pending").to_string();
            let id = match d.get("id") {
                Some(Value::Number(n)) => n.as_i64().unwrap_or(0),
                Some(Value::String(s)) => s.parse().unwrap_or(0),
                _ => 0,
            };
            let description = d.get("description").and_then(Value::as_str).unwrap_or("").to_string();
            let blocked_by = d.get("blockedBy").and_then(Value::as_array).into_iter().flatten()
                .map(|b| b.as_str().map(String::from).unwrap_or_else(|| b.to_string())).collect();
            Some(Task { id, status, subject, description, blocked_by })
        }).collect();
    v.sort_by_key(|t| (rank(&t.status), t.id));
    v
}

/// Wrap to `width` columns, continuation lines hang under the text (the glyph is 2 columns).
fn wrap(text: &str, width: usize) -> Vec<String> {
    let room = width.saturating_sub(2).max(10);
    let mut out = vec![String::new()];
    for w in text.split_whitespace() {
        let cur = out.last_mut().unwrap();
        let n = cur.chars().count();
        if n > 0 && n + 1 + w.chars().count() > room { out.push(w.to_string()) }
        else { if n > 0 { cur.push(' ') } cur.push_str(w) }
    }
    out
}

fn ago(secs: u64) -> String {
    match secs { 0..=59 => format!("{secs}s"), 60..=3599 => format!("{}m", secs / 60),
        3600..=86399 => format!("{}h", secs / 3600), _ => format!("{}d", secs / 86400) }
}

fn mtime_ns(p: &Path) -> Option<u128> {
    fs::metadata(p).ok()?.modified().ok()?.duration_since(UNIX_EPOCH).ok().map(|d| d.as_nanos())
}

/// Permission-prompt flag written by hooks.nix notify-attention.sh: (flag path, mtime, message).
/// Cleared once the session's task dir changed after it was written, like the Python pane.
fn attention_flag() -> Option<(PathBuf, u128, String)> {
    let sid = session_id();
    if sid.is_empty() { return None }
    let flag = runtime_dir().join(format!("cmode-attention-{sid}"));
    let (m, msg) = (mtime_ns(&flag)?, fs::read_to_string(&flag).ok()?.trim().to_string());
    if let Some(d) = task_dir() {
        let newest = fs::read_dir(&d).into_iter().flatten().flatten().filter_map(|e| mtime_ns(&e.path()))
            .chain(mtime_ns(&d)).max().unwrap_or(0);
        if newest > m { let _ = fs::remove_file(&flag); return None }
    }
    Some((flag, m, msg))
}

/// Notify once per item per session; the seen-keys file is shared with the Python pane.
fn notify(tasks: &[Task], flag: &Option<(PathBuf, u128, String)>) {
    let sid = session_id();
    if sid.is_empty() { return }
    let seen_f = runtime_dir().join(format!("cmode-notified-{sid}"));
    let seen_s = fs::read_to_string(&seen_f).unwrap_or_default();
    let mut seen: Vec<String> = seen_s.split_whitespace().map(String::from).collect();
    let mut items: Vec<(String, String)> = tasks.iter().filter(|t| t.status == "blocked")
        .map(|t| (if t.id != 0 { t.id.to_string() } else { t.subject.clone() }, t.subject.clone())).collect();
    if let Some((_, m, msg)) = flag {
        items.push((format!("prompt-{m}"), if msg.is_empty() { "waiting for you".into() } else { msg.clone() }));
    }
    let new: Vec<_> = items.into_iter().filter(|(k, _)| !seen.contains(k)).collect();
    if new.is_empty() { return }
    seen.extend(new.iter().map(|(k, _)| k.clone()));
    let _ = fs::write(&seen_f, seen.join("\n"));
    if in_dash() { run(&["kitten", "@", "focus-tab", "--match", &tab_match()]); }
    for (_, s) in new {
        let s: String = s.chars().take(200).collect();
        let _ = Command::new("notify-send").args(["-a", "Claude Code", "-u", "normal", "Needs you", &s]).spawn();
    }
}

fn put(o: &mut impl Write, c: Color, s: &str) -> io::Result<()> {
    queue!(o, SetForegroundColor(c), Print(s), ResetColor)
}

/// What the user is looking at: the selected task, the first visible row, the detail card.
struct View { sel: usize, scroll: usize, detail: bool }

fn draw(o: &mut impl Write, tasks: &[Task], flag: &Option<(PathBuf, u128, String)>, stamp: Option<u128>, v: &mut View) -> io::Result<()> {
    let (w, h) = terminal::size().map(|(w, h)| (w as usize, h as usize))?;
    let cols = w.saturating_sub(3).max(24);
    let done = tasks.iter().filter(|t| t.status == "completed").count();
    let total = tasks.len();
    queue!(o, cursor::MoveTo(0, 0), terminal::Clear(ClearType::All))?;
    // Lines are (colour, text) segments; one Vec per screen row.
    let mut rows: Vec<(Option<usize>, Vec<(Color, String)>)> = vec![];
    if let Some((_, _, msg)) = flag {
        let m = if msg.is_empty() { "waiting for you" } else { msg };
        for (i, l) in wrap(m, cols).into_iter().enumerate() {
            rows.push((None, vec![(WARN, format!("{}{l}", if i == 0 { "▲ " } else { "  " }))]));
        }
        rows.push((None, vec![]));
    }
    if total == 0 {
        rows.push((None, vec![(DIM, no_tasks_msg().into())]));
    } else {
        let fill = (20.0 * done as f64 / total as f64).round() as usize;
        rows.push((None, vec![(CYAN, "━".repeat(fill)), (EDGE, "━".repeat(20 - fill)), (DIM, format!("  {done}/{total}"))]));
        rows.push((None, vec![]));
        let now = tasks.iter().find(|t| t.status == "in_progress").map_or("waiting", |t| &t.subject);
        for (i, l) in wrap(now, cols).into_iter().enumerate() {
            rows.push((None, vec![(CYAN, if i == 0 { "▸ " } else { "  " }.into()), (TEXT, l)]));
        }
        rows.push((None, vec![]));
        for (n, t) in tasks.iter().enumerate() {
            let (g, gc, tc) = match t.status.as_str() {
                "completed" => ("✓", OK, DIM), "in_progress" => ("●", CYAN, TEXT),
                "blocked" => ("▲", WARN, WARN), _ => ("○", DIM, DIM),
            };
            for (i, l) in wrap(&t.subject, cols).into_iter().enumerate() {
                rows.push((Some(n), vec![if i == 0 { (gc, format!("{g} ")) } else { (gc, "  ".into()) }, (tc, l)]));
            }
        }
    }
    let age = stamp.map(|s| ago((SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos().saturating_sub(s) / 1_000_000_000) as u64));
    queue!(o, cursor::MoveTo(1, 0))?;
    put(o, CYAN, "CLAUDE · TASKS")?;
    let meta = [(total > 0).then(|| format!("{done}/{total}")), age.map(|a| format!("updated {a} ago"))]
        .into_iter().flatten().collect::<Vec<_>>().join(" · ");
    if !meta.is_empty() { put(o, DIM, &format!("  {meta}"))? }
    queue!(o, cursor::MoveTo(1, 1))?;
    put(o, EDGE, &"─".repeat(w.saturating_sub(2)))?;
    let body = h.saturating_sub(2).max(1);
    v.sel = v.sel.min(total.saturating_sub(1));
    // Keep the selected task's rows on screen.
    let first = rows.iter().position(|r| r.0 == Some(v.sel)).unwrap_or(0);
    let last = rows.iter().rposition(|r| r.0 == Some(v.sel)).unwrap_or(0);
    if first < v.scroll { v.scroll = first }
    if last >= v.scroll + body { v.scroll = last + 1 - body }
    v.scroll = v.scroll.min(rows.len().saturating_sub(1));
    for (y, (tag, row)) in rows.iter().skip(v.scroll).take(body).enumerate() {
        queue!(o, cursor::MoveTo(1, (y + 2) as u16))?;
        let on = *tag == Some(v.sel);
        if on { queue!(o, SetBackgroundColor(PANEL))?; }
        for (c, s) in row { put(o, *c, s)? }
        if on { queue!(o, terminal::Clear(ClearType::UntilNewLine), ResetColor)?; }
    }
    if v.detail && total > 0 {
        let t = &tasks[v.sel];
        let mut card = vec![(CYAN, t.subject.clone())];
        let mut meta = format!("status: {}", t.status);
        if !t.blocked_by.is_empty() { meta += &format!("   blocked by: {}", t.blocked_by.join(", ")) }
        card.push((DIM, meta));
        card.push((TEXT, String::new()));
        let desc = if t.description.is_empty() { "no description" } else { &t.description };
        card.extend(desc.lines().flat_map(|l| wrap(l, cols.min(96))).map(|l| (TEXT, l)));
        let cw = card.iter().map(|c| c.1.chars().count()).max().unwrap_or(0).min(cols).max(20);
        let top = (h.saturating_sub(card.len() + 2) / 2) as u16;
        let left = (w.saturating_sub(cw + 4) / 2) as u16;
        queue!(o, SetBackgroundColor(PANEL))?;
        queue!(o, cursor::MoveTo(left, top))?; put(o, CYAN, &format!("╭{}╮", "─".repeat(cw + 2)))?;
        for (i, (c, l)) in card.iter().take(h.saturating_sub(2)).enumerate() {
            queue!(o, cursor::MoveTo(left, top + 1 + i as u16))?;
            put(o, CYAN, "│ ")?; put(o, *c, &format!("{l:<cw$}"))?; put(o, CYAN, " │")?;
        }
        queue!(o, cursor::MoveTo(left, top + 1 + card.len().min(h.saturating_sub(2)) as u16))?;
        put(o, CYAN, &format!("╰{}╯", "─".repeat(cw + 2)))?;
        queue!(o, ResetColor)?;
    }
    o.flush()
}

fn main() -> io::Result<()> {
    let mut o = io::stdout();
    terminal::enable_raw_mode()?;
    execute!(o, terminal::EnterAlternateScreen, cursor::Hide)?;
    let mut sig = None;
    let mut view = View { sel: 0, scroll: 0, detail: false };
    let mut alert = false;
    let mut tasks = vec![];
    let mut flag = None;
    let mut stamp = None;
    let mut shown = (0u64, 0u16, 0u16);
    loop {
        let now_s = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs();
        let dir = task_dir();
        // Cheap signature, like the Python pane: file mtimes + flag + size; rebuild only on change.
        let s = (dir.as_ref().map(|d| fs::read_dir(d).into_iter().flatten().flatten()
            .map(|e| mtime_ns(&e.path()).unwrap_or(0)).sum::<u128>()), attention_flag().map(|f| f.1));
        let size = terminal::size().unwrap_or((0, 0));
        let ticked = now_s / 5 != shown.0 / 5; // keeps "updated Ns ago" moving
        if sig.as_ref() != Some(&s) || ticked || (size.0, size.1) != (shown.1, shown.2) {
            if sig.as_ref() != Some(&s) {
                tasks = dir.as_deref().map(load_tasks).unwrap_or_default();
                flag = attention_flag();
                notify(&tasks, &flag);
                let now_alert = tasks.iter().any(|t| t.status == "blocked") || flag.is_some();
                if now_alert != alert && in_dash() {
                    run(&["kitten", "@", "set-tab-title", "--match", &tab_match(), if now_alert { "▲ tasks" } else { "tasks" }]);
                }
                alert = now_alert;
                stamp = dir.as_ref().and_then(|d| fs::read_dir(d).ok()?.flatten().filter_map(|e| mtime_ns(&e.path())).max());
                sig = Some(s);
            }
            draw(&mut o, &tasks, &flag, stamp, &mut view)?;
            shown = (now_s, size.0, size.1);
        }
        if event::poll(POLL)? {
            if let Event::Key(k) = event::read()? {
                if view.detail {
                    // Esc, q or Enter closes the card; q does not quit from inside it.
                    if matches!(k.code, KeyCode::Esc | KeyCode::Char('q') | KeyCode::Enter) { view.detail = false }
                    shown.0 = 0;
                    continue;
                }
                match k.code {
                    KeyCode::Char('q') => break,
                    KeyCode::Enter => view.detail = !tasks.is_empty(),
                    KeyCode::Char('c') if k.modifiers.contains(KeyModifiers::CONTROL) => break,
                    KeyCode::Char('r') => { let _ = attention_flag().map(|f| fs::remove_file(f.0)); sig = None }
                    KeyCode::Down | KeyCode::Char('j') => view.sel += 1,
                    KeyCode::Up | KeyCode::Char('k') => view.sel = view.sel.saturating_sub(1),
                    _ => {}
                }
            }
            shown.0 = 0;
        }
    }
    execute!(o, cursor::Show, terminal::LeaveAlternateScreen)?;
    terminal::disable_raw_mode()
}

#[cfg(test)]
mod tests {
    use super::*;
    fn tmp(name: &str) -> PathBuf {
        let d = env::temp_dir().join(format!("cmode-tasks-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&d); fs::create_dir_all(&d).unwrap(); d
    }
    #[test]
    fn sorts_like_python_and_skips_bad_files() {
        let d = tmp("sort");
        for (f, j) in [("1", r#"{"id":"1","subject":"done one","status":"completed"}"#),
            ("2", r#"{"id":2,"subject":"pending two"}"#),
            ("3", r#"{"id":"3","subject":"active","status":"in_progress"}"#),
            ("4", r#"{"id":"4","subject":"stuck","status":"blocked"}"#),
            ("5", r#"{"id":"5","subject":""}"#), ("6", "not json")] {
            fs::write(d.join(format!("{f}.json")), j).unwrap();
        }
        let got: Vec<_> = load_tasks(&d).into_iter().map(|t| t.subject).collect();
        assert_eq!(got, ["active", "stuck", "pending two", "done one"]);
    }
    #[test]
    fn keeps_description_and_blockers_for_the_detail_card() {
        let d = tmp("detail");
        fs::write(d.join("1.json"), r#"{"id":"1","subject":"s","status":"blocked","description":"why","blockedBy":["2",3]}"#).unwrap();
        let t = &load_tasks(&d)[0];
        assert_eq!((t.description.as_str(), t.blocked_by.clone()), ("why", vec!["2".to_string(), "3".to_string()]));
    }
    #[test]
    fn wraps_with_hang_and_never_loses_words() {
        let t = "alpha beta gamma delta epsilon zeta eta theta iota kappa";
        let l = wrap(t, 24);
        assert!(l.len() > 1 && l.iter().all(|x| x.chars().count() <= 22));
        assert_eq!(l.join(" "), t);
        assert_eq!(wrap("", 40), [""]);
    }
    #[test]
    fn ago_matches_python() {
        assert_eq!((ago(5), ago(125), ago(7300), ago(200000)), ("5s".into(), "2m".into(), "2h".into(), "2d".into()));
    }
}
