# When `inbox.py` could not get a part

`inbox.py fetch` already does the normal route for every kind: yt-dlp logged out for YouTube,
Instagram, TikTok, Weibo, Bilibili and Facebook, whisper when there are no captions, oEmbed for X (plus Thread Reader through Jina for a cut post),
clone plus README plus vet for GitHub, Jina Reader and the page's pictures for the rest, and
uploaded files from `crew-vault/inbox-files/`. Open this file for a share whose `missing:` line is
not empty. Links stay single-quoted in every command.

## By platform

| Missing | Do |
|---|---|
| Instagram, everything | Read the caption from `og:description` (`curl -sL -A 'Mozilla/5.0' '<url>'`), or from `https://www.instagram.com/reel/<id>/embed/captioned/`. Nothing there: wait or ask, below. |
| Instagram story | Always needs a login. Judge the link and the sharer's text. |
| X: pictures, thread, or a deleted post | oEmbed gives the first post's text only, cut at about 280 characters. Search the web for the post's own words or the tool it names. |
| X: post text cut off | A post ending in "…" is already looked up at `threadreaderapp.com/thread/<id>.html` through Jina; missing means it had a login page or no full copy. Search the web for the post's own words. |
| Threads: video | Not in the page logged out. Judge the text and the cover picture, and search for the video it describes. |
| Page: Jina error or empty | `defuddle parse '<url>' --md` if it is on PATH, else the page's meta tags. |
| Diagram tools (excalidraw, figma, miro, …) | They draw in the browser: the title and the `og:image` are all there is. |
| Reddit, LinkedIn | Often blocked (Reddit's `.json` answers 403, LinkedIn profiles 999). Judge on the title and the sharer's text. |
| Xiaohongshu | An `xhslink.com` link through Jina returns the title and full caption logged out (measured on #315). `xhslink.cn` lands on a login page. |
| Douyin, Zhihu questions | Login wall (measured 2026-11-26 and 2026-11-28). The caption is often in the share text itself: `看看【某人的作品】…`. |
| Zhihu answer | `zhihu.com/en/answer/<id>` is open logged out: the full answer comes back through Jina (measured 2026-12-19). |
| WeChat article | `mp.weixin.qq.com` sends curl and Jina to a CAPTCHA page with no text (measured 2026-12-19 on three articles). Share text only. |
| Kuaishou, Douban, Toutiao, LINE, Kakao, Naver | Unmeasured. Share text first, then Jina, then yt-dlp. Write down here what worked. |
| A frame too small to read | `ffmpeg -ss <seconds> -i '<file>' -frames:v 1 <scratch>/f.jpg`, then Read it. |

Judge Chinese, Japanese and Korean text as it stands; write the verdict in English.

## Wait or ask

- **Blocked now, may clear** (Instagram got nothing, issue under 24 hours old by `createdAt`): add
  `retry`, post no comment.
- **Instagram past 24 hours:** add `needs-you`, remove `inbox` and `retry`, and post exactly:
  `Instagram blocked this one. Paste the caption or attach the video if you want it judged.`
- **A login wall with no caption in the share, any platform:** the same labels at once, because a
  wall does not clear by itself, and post exactly:
  `<Platform> needs a login to show this one. Describe it in one sentence if you want it judged.`
  The share page shows a box for the answer.

Everything stays logged out: no cookies, no logged-in browser, no social account.
