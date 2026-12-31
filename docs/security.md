![Security: what is protected, how it was tested, what is missing](/docs/images/security-banner.svg)

Spur is built to run on one computer or behind your company's own login. **It is not ready to be opened to the internet as it is.** This page says what is protected, how that was tested, and what is still missing.

[AI and prompt injection](#ai-and-prompt-injection) · [Signing in](#signing-in) · [Data and roles](#data-and-roles) · [Website](#website) · [Not built yet](#not-built-yet) · [Before others can reach it](#before-others-can-reach-it) · [Report a problem](#report-a-problem)

| Area | State |
|---|---|
| Orders to the AI hidden in notes or names | Protected in five layers, with one known limit |
| Login, sessions and roles | Protected and tested |
| Laundering labels, payments and history | Separated by database roles and tested |
| Second login factor, HTTPS, limits per address | **Not included.** Use a proxy and your company login |
| Check by an independent tester | **Not done** |

---

## AI and prompt injection

Payers write notes, and customers choose their names. Both can contain orders for the AI.

![Five layers: filter, few powers, proof, fixed rules, a person](/docs/images/security-layers.svg)

| Layer | What it does |
|---|---|
| **1. Filter** | Checks notes, names, trades and other outside text before a model sees them. In the tests it finds all 56 attacks it was built with, but only 15 of 28 others |
| **2. Few powers** | Agents have reading tools for one case. They cannot open websites, send messages or change data |
| **3. Proof** | A claim counts only if the record it cites exists and its numbers are right. A model from another provider then checks the sentence |
| **4. Fixed rules** | Closing is never suggested if the risk is 80% or more, or if an attack was found in the case |
| **5. A person** | The AI writes a draft. Only an analyst can close a case |

**Known limit:** if an attack gets past the filter and takes over the model, it can still steer the draft of a medium-risk case with one true but unimportant fact. The analyst has to notice that. A test records this limit, so that it is not forgotten.

**With a real AI model,** payment details, owner names and notes are sent to its provider. With `SPUR_LLM_PROVIDERS=fake`, nothing leaves your computer.

---

## Signing in

| Risk | Protection |
|---|---|
| Stolen password table | Passwords are stored as slow, salted scrypt hashes |
| Guessing | Five wrong passwords pause that name for 15 minutes, also on the change password page |
| Finding out who has an account | Unknown names get the same answer after the same slow work |
| Weak passwords | At least 12 characters. Common ones and ones with the username are refused |
| Stolen session | Scripts cannot read the cookie. Sessions end after 8 hours, and all of them end when the password changes |
| Another website acting for you | Changes need a secret token that only Spur's page knows, and the cookie is never sent from other sites |
| Overloading the login | Only a few passwords are checked at once, and requests over 64 KB are refused |

Every address except the login and the health check needs a session. A test goes through all of them, so a new address cannot be forgotten.

---

## Data and roles

- **The server decides.** It checks the role at every request. Hiding a button is never the protection.
- **Each part has its own database role.** The website and the agents cannot read the laundering labels, change payments, or change or delete the history.
- **Secrets are split.** The website's container holds only its own database password, and no AI key.
- **Containers have few rights.** They run without administrator rights, on a read-only disk, and are reachable only from this computer.

---

## Website

- Text from customers, payments and AI models is always shown as text, never run as code. A content security policy blocks code from other places.
- What people type is passed to the database as values, never as part of a command. Control characters are removed.
- Case data is never stored by the browser. Errors do not repeat what was typed or show internal details.
- Spur answers only to the names in `SPUR_ALLOWED_HOSTS`.

---

## Not built yet

- Signing out after some time without use, and a second factor.
- A record of who opened a case. The history covers investigations, questions and decisions.
- A limit on how many investigations one person can start, and a spending limit for Groq and Gemini.
- Encryption of the files in `data/`, which hold payments and labels in readable form.
- Attacks through customer names were tested with the built-in fake model only, not with real AI models.

---

## Before others can reach it

1. **Put it behind a proxy with HTTPS** that also limits requests per address. Spur limits guesses per name only. Anyone who knows a username can therefore also pause its sign-in for 15 minutes.
2. **Set the public name** in `SPUR_ALLOWED_HOSTS`. Never set `SPUR_COOKIE_SECURE=false` or `SPUR_API_DOCS=true` there.
3. **Use your company's login** with a second factor in front of it.
4. **Decide how long to keep data,** and make backups. Spur does neither.
5. **Ask an independent tester.** The checks here were done by the project itself.

---

## Check it again

```
uv run pytest tests/test_security.py tests/test_injection.py tests/test_permissions.py
npm --prefix frontend audit
uv export --no-hashes --no-emit-project -o requirements.txt
uvx pip-audit -r requirements.txt --no-deps --disable-pip
```

**Result on 31 December 2026:** the website's packages had no known problems. Two Python packages had one each without a fixed version: LightGBM (a crafted model file can harm the computer that opens it) and Pillow (a crafted image can crash it). Both are used only for training and charts, never in the running app. Spur opens only model files it made itself, and no images.

## Report a problem

Please do not describe a security problem in a public issue. Open an issue that only asks for a private contact, without any details.
