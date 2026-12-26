# Ask opens in document view

> Purpose
>
> Records why Ask's default layout went back to document on 2026-12-26.

**Date:** 2026-12-26
**Branch:** `ask-document-default`

## 1. What was wrong

Ask has two layouts on a wide screen. Document labels each side and puts the question on a
full-width tint above its answer. Conversation puts the question in a bubble on the right.
Conversation became the default with the chat-app redesign
([261022](261022-ask-chat-app-layout.md)). That was decided while building it, and the owner had not
been asked. The owner almost never uses it.

## 2. What changed

- **Document is the default at `lg` and wider.** The toggle and both layouts stay.
- **The storage key is now `library:ask-view-mode-v3`.** Every browser that opened Ask since October
  holds "conversation" under `-v2`, whether or not anyone chose it, so the old key is not read. Someone
  who did choose conversation has to choose it once more.
- **A phone keeps the conversation layout.** The clamp below `lg` is as it was.
