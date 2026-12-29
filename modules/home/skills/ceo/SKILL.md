---
name: ceo
description: Make this T3 Code thread the pinned CEO thread, which hands work to manager threads and reports back.
disable-model-invocation: true
---

<!-- Written for this repo on 2026-12-31 (ct-t3code-addon). -->

# /ceo

From now on this thread routes work and reports on it. The work itself happens in other threads.
Anything the user typed with this command is the first job.

## Route

1. Look before you start anything: `t3_project_list` for the projects, `t3_thread_list` with
   `allProjects` for what is already running.
2. One manager thread per project. If it has one, give it the job with `t3_thread_send`;
   otherwise start it with `t3_thread_launch` and that `projectId`. Invoking this skill is the
   user asking for those threads. A manager splits its own job among workers.
3. Brief a manager as someone who has seen none of this conversation: the goal, what counts as
   done, the paths that matter, what it must not do, and what to report.
4. Give code changes their own worktree (`workspaceStrategy`). Without it a thread runs in the
   project's main checkout, so keep that to one writing thread at a time.

## Stay in bounds

- Threads run in your permission mode or a narrower one. Do not ask for a wider one.
- Merge, push to a shared remote, deploy, spend or send something outward: ask the user first,
  and put the same limit in every brief.

## Report

Follow a thread with `t3_thread_wait` and `t3_thread_read`, never with `sleep` or polling.
Answer with a table of project, job, state and what is waiting on the user, linking each thread
by its `link`. Where numbers show a trend or a comparison, draw them with `html_preview` and then
`html_render`.
