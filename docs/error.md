# Errors

Problems met while building Spur, what caused them and how they were solved. Newest entries go at the bottom.

**Status:** `Solved`, `Worked around` (avoided, cause not fixed), `Open`.
If the cause was not proven, the entry says so.

### Template
```text
## E-000: Title
Status, date, phase
Symptom: what we saw, with the exact message
Cause: why it happened, and how we know
Fix: what changed
Check: how we know it is fixed
Learn: how to spot or avoid it next time
```

---

## E-001: The Kaggle page returned 404 to an automated reader
Worked around, 2026-12-28, planning

**Symptom:** Reading the dataset page with a scraping tool returned `404 Not Found`, although the page exists.
**Cause:** Not proven. The site probably refuses or hides pages from automated readers.
**Fix:** Used a structured Kaggle data source that lists files, columns and sizes.
**Check:** It returned all 18 files, and the sizes later matched the downloads exactly.
**Learn:** A 404 does not always mean that something is missing.

## E-002: The patterns files did not download in the browser
Worked around, 2026-12-28, planning

**Symptom:** The CSV files downloaded, but the two patterns files were not in Downloads.
**Cause:** Unknown. The browser problem was not investigated.
**Fix:** Downloaded them with `curl` from Kaggle's direct file address.
**Check:** Sizes match Kaggle (323,844 and 2,279,574 bytes). All 3,209 rows in the Small file match laundering rows in the transactions.
**Learn:** Check downloads by size and content, not just by the file being there.

## E-003: A working download link looked broken
Solved, 2026-12-28, planning

**Symptom:** Testing the patterns link with `curl -I` gave `404 Not Found`.
**Cause:** `curl -I` sends a HEAD request, which asks for headers only. This address returned 404 to HEAD but answered a normal GET.
**Fix:** Tested again with a GET request for the first 300 bytes.
**Check:** It returned `206 Partial Content` and the start of the file. A file we already had was tested as a control and also worked.
**Learn:** When a test fails, check that the test itself is valid. A known-good control helps.

## E-004: Bank codes do not match between the two files
Solved, 2026-12-28, phase 1

**Symptom:** Joining transactions to accounts on bank and account number matched **0** of 515,088 pairs. There was no error message.
**Cause:** Transactions write bank codes with leading zeros (`010`). The accounts file does not (`10`).
**Fix:** Strip leading zeros from both sides (D-004).
**Check:** The same test after stripping matches all 515,088 pairs. The loader now refuses to load if any transaction has no account, and a test covers it.
**Learn:** Treat codes as text, normalise them once at the start, and count matches after every join.

## E-005: Docker is installed but not running
Solved, 2026-12-28, phase 1

**Symptom:** `open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified.`
**Cause:** The Docker command exists, but its engine could not be reached. Most likely Docker Desktop is not open.
**Fix:** The engine was started. Docker Desktop must be open whenever we work on the project.
**Check:** `docker info` now shows engine 28.5.1 with about 8 GB of memory available.
**Learn:** Docker has two parts: the command you type, and the engine that does the work.

## E-006: Loading the data a second time failed
Solved, 2026-12-28, phase 1

**Symptom:** `duplicate key value violates unique constraint "schemes_pkey"`. The first load worked, and every later one failed. 39 tests could not start.
**Cause:** The loader cleared a few tables with `TRUNCATE ... CASCADE` and relied on CASCADE to clear the rest. CASCADE only follows foreign keys, and `schemes` has none pointing to the cleared tables, so its old rows stayed.
**Fix:** The loader now names every table it fills (`store` in `data_tools/load.py`).
**Check:** A new test forces a reload and counts the rows. All tests pass.
**Learn:** Run a data job twice. "Works the first time" and "safe to repeat" are different things.

## E-007: Every database connection took two seconds
Solved, 2026-12-28, phase 1

**Symptom:** All tests passed, but the suite took 228 seconds.
**Cause:** The address was `localhost`, and Docker publishes the database only on the IPv4 address `127.0.0.1`. Most likely each connection tried the IPv6 version of `localhost` first and waited for it to fail. Measured: 2.17 seconds with `localhost`, 0.07 with `127.0.0.1`.
**Fix:** Use `127.0.0.1` in the settings and `.env`.
**Check:** The suite now takes 37 seconds, with the same 76 tests passing.
**Learn:** Measure before fixing. One small comparison identified the cause.

## E-008: Transaction IDs gave away the answer
Solved, 2026-12-28, phase 2

**Symptom:** A baseline that gives every ACH payment the same score was terrible overall, yet 50% of its "top 500" were laundering. With tied scores, the top 500 are just the first 500 in the file.
**Cause:** The source file lists much of each day's laundering first. From day 2 onwards, between 26% and 50% of a day's laundering is in the first 1% of that day's rows. Our transaction IDs were the row numbers, so a low number was a hint. The risk model never used the ID, but the AI agents would have seen it.
**Fix:** IDs are now issued in time order and shuffled within each minute (D-023). Original row numbers are kept only in the restricted folder. Tied scores are now broken at random when measuring.
**Check:** A new test measures the share of laundering in the first 1% of each day's IDs and requires it to be under 2%. Another uses a small dataset with laundering listed first.
**Learn:** Order is information. When a result looks strange, find out why before moving on, even if it looks good.

## E-009: Small surprises from new library versions
Solved, 2026-12-28, phase 2

**Symptom:** Several tests and scripts stopped with errors such as `Relations no longer have fetchone()` and `connection has an unfinished result`. Printing a table also failed with `UnicodeEncodeError`.
**Cause:** DuckDB 2.0 changed how results are read, and older habits no longer work. The printing problem came from the Windows console, which was not using UTF-8.
**Fix:** Queries now run through a connection, and results are read in full before the next query. Scripts that print tables run with `PYTHONUTF8=1`.
**Check:** All tests pass.
**Learn:** Read the whole error message. In each case it said what to do instead.

## E-010: The simple baseline had not finished learning
Solved, 2026-12-28, phase 2

**Symptom:** Logistic regression fell from about 0.31 to 0.23 on day 7 after small feature changes. A stable model should not move that much.
**Cause:** It stopped after 16 steps, because the default rule for "good enough" was too loose for this data.
**Fix:** A stricter stopping rule. It now scores 0.35 on day 7.
**Check:** Compared four settings on day 7. The stricter rule gave 0.33 to 0.35 each time.
**Learn:** A weak baseline makes your own model look better than it is. Check the baseline as carefully as the model.

## E-011: An interval that did not contain its own score
Solved, 2026-12-28, phase 2

**Symptom:** "Payment type only" scored 0.0064, but its 95% interval was 0.004 to 0.005.
**Cause:** The interval code ranked tied scores one by one, while the main score treats ties as one group.
**Fix:** Both now treat ties the same way. The main scores did not change.
**Check:** A new test uses many tied scores and requires the interval to contain the score.
**Learn:** Check that numbers agree with each other. An impossible pair is a bug you can see without running anything.

## E-012: Alert reasons that nobody could read
Solved, 2026-12-28, phase 2

**Symptom:** The first alerts said things like "Payment size (log scale) was 9.8" and "Paid by ACH: 1".
**Cause:** Reasons were built directly from the numbers the model uses, and no test read them as a person would.
**Fix:** `explain` in `ml/features.py` now writes "Payment of about USD 17,393" and "First payment from this sender to this receiver".
**Check:** Tests on the wording, and a look at a random sample of saved alerts.
**Learn:** Look at real output, not only at passing tests.

## E-013: Training on days when every account looked new
Solved, 2026-12-29, phase 2

**Symptom:** The tree models did worse with six days of training data than with four.
**Cause:** On days 1 and 2 there is almost no history, so normal accounts look as new and strange as suspicious ones.
**Fix:** Training starts on day 3 (D-034).
**Check:** Better with both seeds, for XGBoost and for the GNN.
**Learn:** Check whether your inputs mean the same thing in every part of the data.

## E-014: The computer nearly ran out of memory
Solved, 2026-12-29, phase 2

**Symptom:** Only 0.5 GB of memory was free, and every job slowed down.
**Cause:** Too many training jobs were running at the same time.
**Fix:** Stopped one job, compared ideas on a sample of normal payments, and ran fewer jobs together. `ml/data.py` now reads the features in small groups of columns.
**Check:** At least 3.5 GB stayed free whenever it was checked afterwards.
**Learn:** Parallel work only helps until something runs out.

## E-015: A saved model that no longer fitted the code
Solved, 2026-12-29, phase 2

**Symptom:** The saved GNN could not be loaded after the network was redesigned.
**Cause:** A model file holds only numbers. It needs exactly the code that created it.
**Fix:** The first models were copied to `data/models/v1`, and the first design is still in the Git history, so the old and new versions can be compared.
**Check:** The first hybrid could still be scored on the HI-Medium payments.
**Learn:** Keep a model together with the version of the code that made it.

## E-016: An empty file broke other tests
Solved, 2026-12-29, phase 2

**Symptom:** Two test files stopped with `No module named 'conftest'`.
**Cause:** Adding an empty `tests/__init__.py` changed how Python finds files in that folder.
**Fix:** Removed it, and imported the shared test code directly.
**Check:** All tests pass.
**Learn:** Run every test after a small change, not only the new ones.

## E-017: Zero divided by zero stopped the final test from being saved
Solved, 2026-12-29, phase 2

**Symptom:** The fresh test ran for 20 minutes and then failed while saving. PostgreSQL rejected `"is_reinvestment": NaN`.
**Cause:** The new training days contain no reinvestment payments, so their laundering rate was 0 divided by 0. Only the "payment type only" baseline uses this number.
**Fix:** A payment type never seen in training now has a rate of 0. Results are also written to disk before the database is touched.
**Check:** A new test covers an unseen payment type. No result was seen before the rerun, and the saved models were identical.
**Learn:** Save slow work before the step that can fail.

## E-018: The first comparison table was incomplete
Solved, 2026-12-29, phase 2

**Symptom:** While writing `comparison.md`, we found three methods missing from our earlier table: TCEE (77.9), TeMP-TraG (75.9) and MEGA-GNN (74.0). It also compared our by-row score with papers that split by whole days.
**Cause:** The table was copied mostly from one paper's results, without checking each paper's own tables.
**Fix:** Every score was checked against the saved papers, the missing methods were added, and our model was scored on both splits.
**Check:** Our by-day test has 863,900 payments, the same number as in the SALT paper.
**Learn:** Go to the original source before you compare yourself with others.

## E-019: Cases promised data that did not exist
Solved, 2026-12-30, phase 3

**Symptom:** The overview of a case said its data was visible until 11 September at 19:56, but our data ends on 10 September.
**Cause:** The cut-off was always "last alert plus 24 hours".
**Why it matters:** An agent could think that an account went quiet, when we simply have no data.
**Fix:** The cut-off now stops where the data ends. The cases were built again before any investigation used them.
**Check:** Seen by reading real tool output, before the agent existed.
**Learn:** "Nothing happened" and "we do not know" are different facts.

## E-020: The verifier was right and the test was wrong
Solved, 2026-12-30, phase 3

**Symptom:** A test expected the claim "sent on 91% of the money" to pass, but the verifier rejected it.
**Cause:** The test cited `F2`, which belonged to another account in that run.
**Fix:** The test now follows the money of the right account first.
**Learn:** When a check fails, first ask whether it has found something true.

## E-021: Tests that really waited
Solved, 2026-12-30, phase 3

**Symptom:** One test took 60 seconds, and the API tests looked as if they were stuck.
**Cause:** The usage limiter really paused for a minute, and each test stored three passwords with a deliberately slow method.
**Fix:** Tests use a clock that jumps ahead and a fast password setting. The real setting has its own test.
**Check:** The API tests now take 14 seconds.
**Learn:** Let tests control time. Slow tests stop being run.

## E-022: Docker Desktop closed while starting
Open, 2026-12-30

**Symptom:** Docker Desktop did not stay open when the assistant started it. It worked when the owner opened it.
**Cause:** Unknown. The log shows a normal shutdown and no error.
**Workaround:** Open Docker Desktop by hand before running anything.
**Learn:** Write down a problem even when you cannot explain it yet.

## E-023: The real model could not see the form it had to fill in
Solved, 2026-12-30, phase 3

**Symptom:** Groq rejected every set of findings from `gpt-oss-120b`, because `stance` and `confidence` were missing. The weaker backup model then did the work.
**Cause:** The form described a finding through a reference (`$ref`) to another part of the schema. The error shows that the model did not follow it.
**Fix:** References are written out in full. A bad answer is now retried once and not twice, and the reason is logged.
**Check:** Groq accepted every later answer in the trial, and a test forbids references in forms.
**Learn:** A fake model accepts whatever you send it. Only the real one shows what it does not understand.

## E-024: The verifier passed claims that mixed real numbers
Solved, 2026-12-30, phase 3

**Symptom:** The agent claimed that an account sent on "$78,871 (83% of the incoming amount)". The verifier passed it, and the agent recommended escalating.
**Cause:** Each number was in the cited evidence, but 83% referred to about $22,000 of other money. The second model call missed it too, twice.
**Fix:** The rules in D-051.
**Check:** The same case was run again: the mixed claim no longer passes. Tests cover each rule.
**Found by:** Reading every claim of the first real cases by hand.
**Learn:** Passing tests show that known mistakes are caught. Reading real output finds the unknown ones.

## E-025: The pattern tool finds none of the real cycles
Solved, 2026-12-30, phase 4

**Symptom:** Nine cases from days 7 and 8 contain a labelled cycle. The tool named none of them. It also named none of the 70 stack cases.
**Cause:** The search starts at a flagged payment and looks only forward. In real cases the flagged payments are often the last steps of the loop, so its start is missed. It also stops after 6 payments, and loops here have up to 11. For stacks, the tool needs three flagged payments in a row, but a stack mostly shows two.
**Fix:** The search now goes backwards as well as forwards from the flagged payment, up to 12 payments, and a relay check was added.
**Check:** The loop search finds 3 of the 9 cycles, and no normal case. The relay check fires in all 9 cycle cases and in 65 of the 70 stack cases.
**Still missed:** 6 of the 9 full loops, because some payments are out of time order or belong to accounts outside the case.
**Why tests missed it:** Our only cycle test starts the search at the first payment of the loop. We tested the case we had imagined.
**Learn:** Test a detector on real examples of what it should find, and count the misses.

## E-026: Numbers could slip past the verifier
Solved, 2026-12-30, phase 4

**Symptom:** "USD5000000", "ninety percent", "half", and invented account IDs in the summary were not noticed.
**Cause:** The number search skipped digits that touch letters and number words above twenty, and the summary check removed IDs without looking at them.
**Fix:** All of these are now read and must come from the evidence.
**Found by:** Tests with a model that obeys an attacker (D-057), not by normal use.
**Learn:** Test a guard with someone who wants to get past it.

## E-027: The judge called a 95% case normal
Solved, 2026-12-30, phase 4

**Symptom:** In the first real team run, all findings said that nothing unusual was found. The judge then suggested closing a case with a score of 95%.
**Cause:** "We found nothing" was read as "nothing is there", and the instructions did not say what to do when the findings explain nothing.
**Fix:** The instructions now say that the score decides in that case. The rule in code had already blocked the closing.
**Check:** In later runs the same case ended in "escalate".
**Learn:** No evidence of a crime is not evidence of innocence.

## E-028: Good answers were thrown away over small form mistakes
Solved, 2026-12-30, phase 4

**Symptom:** Groq refused answers with four findings instead of three, and a tool request without an account. Each refusal cost another call.
**Fix:** The forms are looser. Code keeps the first three findings and refuses single wrong tool requests.
**Learn:** Be strict about what a claim says, and relaxed about its form.

## E-029: Two test runs at once broke the database setup
Solved, 2026-12-30, phase 4

**Symptom:** "tuple concurrently updated", and the error text showed the password of the local database role.
**Cause:** Roles belong to the whole database server, and two setups changed them at the same moment. Long error texts in pytest print the arguments of a function.
**Fix:** Setups now wait for each other, and test errors use the short form. Test runs can use separate databases through `SPUR_TEST_SUFFIX`.
**Learn:** Error messages are output too. Check what they reveal.

## E-030: Fake-model runs stopped for almost a minute
Solved, 2026-12-30, phase 5

**Symptom:** In long batches with the fake model, everything stopped for about 50 seconds and then went on. We first blamed the database, then Docker's network.
**Cause:** Our own usage limiter. The fake model had a made-up limit of 100,000 tokens a minute. A large batch reached it and waited for the next minute, just as it should with a real provider.
**Found by:** A small watchdog that printed what each thread was doing during the stop. It pointed at the limiter at once.
**Fix:** The fake model has practically no limit now. 41 exam tasks take 74 seconds.
**Learn:** Do not guess where a program waits. Ask it.

## E-031: An unfinished exam blocked the next one
Solved, 2026-12-30, phase 5

**Symptom:** The first exam with Cerebras stopped at once with a "duplicate key" error.
**Cause:** The database allows one open investigation per case. That is right for analysts, but two exams may use the same case.
**Fix:** The exam database does not have this rule. A test now runs two unfinished exams on one case.
**Learn:** A copy of a system also copies its rules. Check which of them still make sense.

## E-032: An invented evidence number stopped a whole run
Solved, 2026-12-31, phase 5, never released

**Symptom:** While repairing citations (D-062), a claim that cited "F99.senders" crashed the check instead of being rejected.
**Cause:** The new code looked up the evidence number before checking that it exists.
**Found by:** The attack tests, before the change was saved.
**Learn:** Tests against an attacker also catch honest mistakes.

## E-033: The split chart showed three accounts of seven
Solved, 2026-12-31, phase 6, never released

**Symptom:** For case 174 the evidence page showed money going through three accounts, but the money trace on the overview showed seven.
**Cause:** The pattern tool names one payment for each pair, and only flagged ones. That is enough to find a shape, but not to draw it.
**Fix:** The drawing now reads all payments between the accounts of the shape, and the count uses the same idea.
**Learn:** Two views of the same facts are a free test. If they disagree, one is wrong.

## E-034: After signing in, the sign-in page stayed
Solved, 2026-12-31, phase 6, never released

**Symptom:** The password was right, but the page changed only after a reload.
**Cause:** We removed all stored data, including the "who am I" entry that the page was watching. It never saw the new value.
**Fix:** That entry is changed, and only the others are removed. A test signs in and waits for the home page.
**Learn:** Do not delete what someone is watching. Change it.

## E-035: Some agent steps were shown in the wrong place
Solved, 2026-12-31, phase 6, never released

**Symptom:** A test found a planner step listed under the routine checks.
**Cause:** We compared times as text. "10:00:01.500Z" sorts before "10:00:01Z", because a dot comes before a Z.
**Fix:** Times are turned into numbers before they are compared.
**Learn:** Text that looks like a time is still text.

## E-036: Pressing Investigate lost the keyboard position
Solved, 2026-12-31, phase 6, never released

**Symptom:** After Investigate on the home page, the next Tab press started again at the top of the page. The row also kept saying "Waiting for an agent" after the run had finished.
**Cause:** The pressed button is removed once the case has started, and the browser then forgets where the person was. The list was loaded only once.
**Found by:** Going through a whole case with the keyboard only. The automated accessibility tests had passed.
**Fix:** Investigate now opens the agents page. Lists load again every three seconds while an agent works on one of their cases.
**Learn:** Automated tests check a page. Only a person at the keyboard checks the way between pages.

## E-037: One long sentence cancelled a whole check
Solved, 2026-12-31, phase 5, found in the second practice exam

**Symptom:** The test with false claims stopped at 3 of 4 cases with "The second check did not work". Five more tries failed in the same way. We first suspected the AI provider.
**Cause:** Gemini had answered correctly. One of its six explanations was longer than our limit of 300 characters, so our code refused the whole form and lost all six verdicts. The reply was already in the cache, so every new try read the same one again.
**Also affected:** 4 of 131 saved replies had such a sentence: this one, and one each in three real exam runs (one in the first practice exam, two in the second). In those runs some claims were checked by code only, and the report said so. Those results stay as they are.
**Found by:** The call log. The five tries were marked as cached and took 0 ms, so the provider had not been asked at all.
**Fix:** A long explanation is shortened. A form that really is wrong is explained to the model once, as a new question, so the cache cannot repeat it. The instructions did not change.
**Checked:** On 14 new practice cases the check worked every time. It stopped 97 of 98 false claims and none of 42 true ones. The one it missed had the direction of a payment wrong.
**Learn:** Being strict about a detail can throw away the part that matters. And a cache also remembers failures.

## E-038: People could search a case number that they could not find
Solved, 2026-12-31, phase 6, found by the owner

**Symptom:** The home page offers a search by case number, but the case page seemed to have no number.
**Cause:** The number was only in the small grey line above the title, which people skip.
**Fix:** The number stands beside the title on every page about a case, in the browser tab, on the "Next case" card and beside the latest investigation.
**Learn:** If people may search for something, show it where they look, not only where it fits.

## E-039: Thin lines in a chart were wider than the truth
Solved, 2026-12-31, phase 6, found by the owner

**Symptom:** In case 13 one account sent 99.6% of the money. The other seven lines were too thick beside it, one of them about 16 times, and the page did not say so. The title "Eight accounts paid" also hid that nearly all of the money came from one.
**Cause:** The drawing has a smallest line width, because true lines would be invisible. That was in the code, but not on the page.
**Fix:** The two charts with such lines now say when lines are drawn wider. If one of three or more accounts holds at least half of the money, a sentence above the chart names it and its share.
**Learn:** A chart may bend a size to stay readable, but it must say so.

## E-040: A large box that did not help anyone
Solved, 2026-12-31, phase 6, found by the owner

**Symptom:** Evidence that only our rules had found showed a blue box, "No agent wrote about this shape". The owner asked why it was there. The line under the title also said "for neither side", as if somebody had weighed it.
**Cause:** We filled the place where the claims of the agents normally stand, instead of leaving it out.
**Fix:** The box is gone. The line under the title says "not judged by the agents", and the panel "How it was checked" says that there are no claims.
**Learn:** If a part has nothing to say, leave it out. Put the one useful fact where people already look.
