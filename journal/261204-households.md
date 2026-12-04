# Households: open signup and many households, the whole run

> Purpose
>
> The run that turned Library from one household's archive into one where
> each person has an account, each account belongs to one or more
> households, and no household can see another's data. This entry covers
> the run as a whole. The entries for each part link from the journal index
> under 2026-12-03 and 2026-12-04.

## 1. The request

Library was built for one household. The owner wanted people to be able to
sign up and get a household of their own. Four answers set the shape
(2026-12-02):

- **Who may create a household:** anyone, through fully open signup.
- **AI use:** shared, with a cap per household.
- **Members:** a household can have several, and a person can join several
  households.
- **Email:** each household gets its own plus-address.

## 2. What shipped

Seven pull requests carried the work, merged from 2026-12-03 to 2026-12-04:

| PR | What it carried |
| --- | --- |
| #254 | Roles, the tenancy schema, the request's household context and the isolation harness |
| #256 | Row-level security, the isolation sweeps, invites and switching, export and erasure, the AI spend ledger and caps, Ask on the API key, PDF passwords per household |
| #259 | An email per account, verification and password reset, public signup behind a flag, public-exposure hardening |
| #260 | Mail filed in the household whose plus-address it was delivered to |
| #261 | The web app: the household switcher, the Household page, Settings → Account, Email-in, signup, and their e2e |
| #262 | Fair job scheduling, per-account limits and each household's storage quota |
| #264 | The tenancy contract (migration 0082) and an isolation probe run from outside |

Server work ran beside the PRs, through the home-server configuration: the
three database roles, the trusted proxy, moving the file store into
household 1's root, and the public hostname.

On 2026-12-04 the probe ran against two households the operator made on
production and passed.

## 3. Decisions that shape the code

1. **Row-level security is the floor, and app filters sit on top.** About 30
   raw-SQL sites, three views and the Core tables sit outside any ORM filter,
   so ORM-only filtering could not have reached them. The isolation suite
   runs twice, once under row-level security and once on a role that
   bypasses it, so the app filters must isolate on their own too.
   `architecture.md` §1.5.1 states the model and names the test behind each
   rule.
2. **Three database roles.** The owner runs migrations; `library_app` runs
   the api and worker, and cannot bypass row-level security; `library_system`
   bypasses it for the periodic jobs and operator commands that span
   households. The api and worker refuse to start on the wrong roles.
3. **The household is transaction-local.** It is set with
   `set_config('app.household_id', h, true)` at the start of each
   transaction, so a pooled connection never carries one request's household
   into the next.
4. **Expand, code, contract.** Old and new images ran against the same
   schema until migration 0082 removed what the old image needed. Signup
   refuses to start while an instance-wide unique is left.
5. **The operator is not a household role.** `users.is_admin` runs the
   instance and gives no access to any household's data. Inside a
   household, roles run viewer < member < admin < owner, and one table,
   `auth/route_policy.py`, gives every route its level.
6. **AI runs on an API key for every household.** The subscription login
   stays an operator-only option. Caps are monthly per household and come
   from one metering wrapper that reserves, settles and releases each call.
7. **Switching household reloads the page.** The frontend's stores hold
   private state that no reset reaches, so a reload is the only reset that
   is sure to be complete. A write from a page that still shows another
   household is refused with `409` before any work.

## 4. How the run went

- **Lanes.** One coordinator session wrote the plan and gated every unit.
  Backend, frontend and signup lanes worked in parallel from the evening of
  2026-12-03, each in its own worktree, with file footprints kept disjoint.
  This docs pass was the last unit.
- **Every unit was gated before its PR existed.** The coordinator reviewed
  each unit against its acceptance criteria. Nine needed a second round or
  more.
- **CI ran once per PR.** The owner keeps GitHub CI runs low, so each lane
  ran every `ci.yml` job locally on the final tree and pushed once.

## 5. What is left

- **Public signup is built and off.** Switching it on needs the terms and
  privacy notice, an SMTP provider, the ALTCHA secret, the enforced
  Content-Security-Policy and the flag in the deployment configuration, then
  the live probe against two throwaway signups. `roadmap.md` §1.1 has the
  list.
- **The public read-only demo** comes in a later run (issue #252). Until
  then the public host shows the sign-in page.
- **Settled at the end:** browsers sign in on the HTTPS address only. The
  session cookie stays `Secure`, and the plain-HTTP LAN origin is not a
  browser target.
- Smaller follow-ups are in `roadmap.md` §1.1 item 4.

## 6. Lessons

- **Code in a plan is a claim until it runs.** Several plan snippets were
  wrong once used against the real schema. Each unit was checked against
  the code on main, never the plan.
- **A favourable fixture proves nothing.** The isolation harness has tests
  that turn each probe red against a leaky query
  (`tests/isolation/test_proves_red.py`), so a green probe means something.
- **A doc stamped one day and merged the next can go red.** Re-stamp edited
  docs to the merge day and run `check_docs` after the final commit.
- **`journal/README.md` merges clean but wrong.** Two PRs that each add an
  entry merge without a conflict into an index that fails `--check`, so it
  is regenerated after every rebase.
