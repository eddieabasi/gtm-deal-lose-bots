# GTM bot Slack messages

Checked against Slack's Block Kit guidance on 6 December 2026
([Designing with Block Kit](https://docs.slack.dev/concepts/designing-with-block-kit/),
[section fields](https://docs.slack.dev/reference/block-kit/blocks/section-block)).
Every message from these bots uses the same order. `gtm_agents/slack/blocks.py` builds it.

## Order

1. **Header.** One plain-text line, at most 150 characters. It names the message and the subject. `Win-loss · 30 Nov – 6 Dec`. `Deal review · Northwind renewal`. `Write loss reasons to the CRM?`
2. **Scoreboard.** A section `fields` grid, two cells per row, at most ten cells. Each cell is `*Label*` and the value on the next line. The first row must still make sense if nothing below it is read.
3. **One section per remaining idea.** A bold label, then short lines. Do not give an empty group its own block.
4. **Quotes.** Notes and evidence use a Slack quote (`>`). The deal name and the reason come first, then the words from the CRM.
5. **Context.** Small footer only: extractor, write-back, signal count. Not part of the story.
6. **Actions, when a person must decide.** One primary button for the write, one plain button for leaving the CRM unchanged. The button label says what will happen. A context line above the buttons says nothing is written until they approve.

A divider sits only between the scoreboard and the detail, and between the detail and the quotes.

## What each message carries

| Message | Scoreboard | Detail |
| --- | --- | --- |
| Win-loss digest | Closed, won, lost, win rate, lost revenue, top reason | Loss reasons, then where they landed (segment, competitor, stage), then quotes |
| Deal review | Deal, risk index, stall | Next action, what to watch for, MEDDICC gaps, missing stakeholders |
| CRM write-back | The deals and the reason that would be written | Approve writes. Reject writes nothing |

An empty win-loss window keeps the scoreboard and one line: `No losses in this window.`

## Rules

- Bold is a single asterisk. User text is passed through `slack_text`, which strips `*`, `_`, `` ` ``, and `~` so a deal name cannot turn the rest of the line into formatting.
- The notification fallback (`text`) repeats the header facts. Slack shows it in the push notification.
- Do not add emoji, color-only meaning, or a second visual system. Reject stays an unstyled button because declining a write is the safe action.
- After someone clicks, the buttons are removed and a context line records what happened.
