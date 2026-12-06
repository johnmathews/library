# A base URL for the API-key client, and none for the subscription

The home server's LLM gateway (an Anthropic-compatible proxy on the infra VM)
is ready for library's API-key calls: extraction, repair, markdown, matter
filing, labelling, Ask on the `api` backend for other households, and the
demo. Moving them is a base URL plus a gateway token in place of the
Anthropic key (work unit W5 of the gateway's engineering-team run in the
home-server repo). This entry is library's half: it adds the base URL.

## What changed

- **`LIBRARY_ANTHROPIC_BASE_URL`** (`Settings.anthropic_base_url`, optional).
  `metered_client` passes it to `new_anthropic_client`, the only place an
  Anthropic client is built, which hands it to `AsyncAnthropic` only when it
  is set. Unset or blank (compose passes an unset `${...:-}` as `""`), calls
  go to Anthropic's own API exactly as before.
- **`build_options` blanks `ANTHROPIC_BASE_URL` and `ANTHROPIC_API_URL`** in
  the Claude CLI's environment, next to the existing `ANTHROPIC_API_KEY`
  blanking.
- `tests/test_llm_base_url.py`: the client uses the setting when set and
  Anthropic's URL when not; a call reaches `<base>/v1/messages` with the token
  as `x-api-key`; a blank setting is unset; the subscription env carries both
  variables blank even when the process has them set. Seen red first (6 of 7;
  the default-URL case already held). Five existing test fakes of
  `new_anthropic_client` took only `api_key` and now accept the new keyword
  (45 tests failed until they did).
- Docs: `docs/llm-backends.md` §7 and a new §9.8, `docs/deployment.md` §1.2
  step 3, and `.env.example`.

## Decisions

- **Library's own setting, not the SDK's `ANTHROPIC_BASE_URL`.** The SDK
  would pick that variable up by itself, so setting it on the container
  would have been a one-line deployment change. But the Claude Code CLI that
  the Agent SDK spawns for the subscription reads it too, and the gateway
  must never carry John's subscription calls this way. A setting with
  library's prefix reaches only the API-key client.
- **Blank both variables in the CLI env anyway.** `env` in
  `ClaudeAgentOptions` is merged over the inherited environment, so leaving
  them out would let a future container-wide value through. Blanking makes the
  subscription's destination independent of how the container is configured.
  `ANTHROPIC_API_URL` is not known to be read by the current CLI; it is
  blanked because it costs nothing and some tools do read it.
- **No base URL argument when unset.** Passing `base_url=None` to the SDK
  would also mean "the default", but leaving the argument out keeps the
  default path what it was. The SDK still honours an `ANTHROPIC_BASE_URL` in
  the process environment then; that is the SDK's documented behaviour and
  only reachable by setting the variable this entry says not to set.

## Not done here

The deployment change (setting the variable and the gateway token in the
library LXC's `.env`) belongs to the home-server repo's `document_library_lxc`
role and is part of W5's rollout, one app at a time.
