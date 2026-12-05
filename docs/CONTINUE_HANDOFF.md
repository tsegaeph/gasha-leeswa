# Gasha Le'Eswa — Continue & Finish Handoff (Dec 5)

**Purpose of this file:** continue from where we stopped on the night of Dec 4, finish and polish to the official criteria, push to GitHub, and build a strong pitch deck. Give this file (plus `REBUILD_MANUAL.md` for technical depth) to the AI assistant you use on Dec 5 (Codex, Claude, ChatGPT…).

**Rules for the AI assistant:** read `AGENTS.md` in the repo first. Work one task at a time; run `pytest -q` after each change; commit locally after each working step; never read `.env`; never push until the human says so.

---

## 1. Situation

- **Event:** BRUH-Enat Women's Tech Innovation Hackathon 2026, ALX Capstone Tech Hub, Lideta. Day 1 = **Dec 5**: criteria released 10:00, build 10:15–16:15, submission 16:15–16:30 (code freeze, demo video, architecture deck). Up to 6 finalists pitch on **Dec 12** (10 min + 5 min Q&A).
- **Track:** 03 — Protecting Women Online.
- **Team:** merged team (our team + the Le'Eswa team). Our side built the engine and both bots; the Le'Eswa side builds the caseworker dashboard (Next.js + Express) and the optional gesture mode.
- **Organisers' guidance:** we may start before the event but not finish. So we prepared the base; integration, adaptation to criteria and polish happen on Dec 5.
- **Git:** repo at `~/gasha-leeswa`, **committed locally only. No GitHub repository exists yet; nothing has been pushed.** Commit history has real dates (honest record of preparation).
- **Laptop:** Debian Linux, Python 3.11.2, venv `.venv`. Run everything with `.venv/bin/python`.

## 2. Architecture

```
Telegram group ──every message──► Zebegna bot ──classify(context="zebegna")──┐
                                    │ auto-remove serious / alert unsure      │
                                    │ encrypted evidence (memory, 7 days)     ▼
                                    └─ "Help the targeted woman" one-time link ──► Engine (offline, CPU)
                                                                          normalize → translit
Woman / trusted friend ──forwards──► Gasha bot (recipe disguise) ──────►  → rules + exemptions
                                    │ summary only, guidance                → abuse model (TF-IDF)
                                    │ evidence PDF (to build)               → GBV type model (TF-IDF)
                                    │ check-in + 2 consents (to build)      → severity, confidence,
                                    ▼                                         explanation (am/en)
                          Caseworker dashboard (partner team) ◄── minimal JSON referral
```

Stack: Python 3.11 · python-telegram-bot 21 · scikit-learn · cryptography (Fernet) · reportlab + Noto Sans Ethiopic · httpx · pytest · Kaggle (GPU experiments). Both bots run in one process: `python -m run_all`.

## 3. What was done, milestone by milestone

| Milestone | Commit | What it delivered |
|---|---|---|
| M0 Skeleton | 67bce78 | Folder layout, venv, requirements, hello bots, import tests |
| M1 Rule engine | (see `git log`) | Normalization (homophones, evasion, emoji), Latin⇄Ge'ez transliteration generated from Unicode (200 syllables reviewed: all correct), lexicons, rules, `classify()` + CLI |
| Step 0 | 3a694b8 | Dropped Afaan Oromoo (no reviewer on team) → am, am_latn, en |
| M2 Trained models | 82bb638 | Public Amharic data (14,994 rows), TF-IDF abuse model; **Latin augmentation 0.318 → 0.775 macro-F1**; Kaggle afro-xlmr transformer tied (0.773 vs 0.772) → TF-IDF kept |
| M2c GBV-aware | 656aaf3 | Amharic grammar-aware threat rules (-ሻለሁ), conditional blackmail, own-number/hotline/quoted exemptions, GBV type model; type accuracy 38% → 69% |
| M3 Gasha base | 89be8f1 | Disguise, secret word, intro, forward → summary only, guidance, /clear deletes all, commands from code |
| M2d Subtle GBV | 0353112 | New type stalking_control; subtle harassment; indirect threats; negation; **context modes (Gasha sensitive / Zebegna cautious)**; timeouts + retry; 553-row dataset with `group` + `split` |
| M2e Human fixes | 0fd6915 | image_threat, ወይ…ወይ either/or, location doxxing, "possible concern" for model-only flags; GBV-type transformer comparison recorded (TF-IDF wins) |
| M4 Zebegna base | c8d9e66 | Group monitoring, private admin alerts, encrypted evidence, Help the targeted woman codes, run_all, commands, rate limit |
| M4b Auto-remove | 140f648 | Auto-remove clear serious cases, Restore / Keep removed, fallback without Delete right, private /report, /settings toggles |

**Tests:** 523 passing at M4b.

## 4. Numbers for the pitch (and how honest each one is)

| Claim | Number | Honesty note |
|---|---|---|
| Transliteration augmentation on Latin-script Amharic | macro-F1 **0.318 → 0.775** | Clean held-out test (machine-transliterated copy; real Latin typing may score lower) |
| Abuse model precision at 0.7 | **0.92** | Clean test split |
| GBV type accuracy (all 553 rows) | 38% → **85% Gasha / 80% Zebegna** | Development number (rules written from these rows) |
| Our 30 real human messages | 33% → **87%** | Development number (same reason) |
| Safe-message false alarms (rules) | 10 → **0** | Remaining 14 come only from the type model → shown as "possible concern", never automatic |
| Transformer vs TF-IDF | tie on abuse; TF-IDF better on GBV types (0.682 vs 0.651) | Grouped 5-fold CV, identical folds |
| **Final honest test** | *pending* | Teammates' human messages as `split=test` → run `.venv/bin/python -m training.evaluate_gbv` |

## 5. What is left (priority order)

**Must work for the demo**
1. **Zebegna group test** on real Telegram (steps in section 7.2).
2. **M5** (prompt 8.1): evidence PDF with Ge'ez font; check-in + two consents + referral client + mock dashboard; remove Setaweet 6388 everywhere; delete secret-word message on unlock; Zebegna "👁 Show text"; add missed phrases (egelshalehu, egedlshalehu, emetashalehu, alebeleziya).
3. **Wire the flow** (prompt 8.2): Gasha reads Zebegna's handoff code; forward → summary → consent → PDF → check-in → consent → referral.
4. **Connect to the Le'Eswa dashboard** (their API must accept the JSON contract in REBUILD_MANUAL §11; test with the mock first).
5. **Final human test** (prompt 8.3) once teammates' messages are added as `split=test`.
6. **Adapt to the official criteria** (gap check at 10:15).
7. **README, demo video, architecture deck, push to GitHub** (section 9).

**Should** (if time): gesture Mini App option; password-protected PDF; X1 personal-info exposure alert (hashed number, opt-in).

**Roadmap only:** USSD crisis guide, Afaan Oromoo/Tigrinya, voice notes, screenshot OCR, cross-group harasser network, manipulation detection.

**Native-speaker review still needed:** `content/am.yaml`, `engine/explanations.yaml`, `engine/lexicon/patterns.yaml`, `engine/lexicon/subtle.yaml`.

**Verify before the demo:** call **7711** to confirm EWLA's line answers. Do not show **6388** (Setaweet's Alegnta line closed in 2025).

## 6. Dec 5 timeline

| Time | Task |
|---|---|
| 08:30–10:00 | Laptop charged, hotspot ready, `git status` clean, `pytest -q` green, `python -m run_all` running, phones and test group ready |
| 10:00–10:15 | Write every criterion word for word |
| 10:15–10:45 | Gap check (have / partly / missing) → pick max 3 changes; decide if anything in REBUILD_MANUAL must be rebuilt |
| 10:45–12:30 | M5 (if not done), wire Gasha flow, connect dashboard; criteria changes |
| 12:30 | **Checkpoint:** Hana demo story works end to end once |
| 12:30–14:30 | Mentors (engineer: security; GBV specialist: wording/safety); fixes; final human test; native review of Amharic |
| 14:30 | **Feature freeze** |
| 14:30–15:30 | Rehearse demo 3×; record demo video (< 3 min) |
| 15:30–16:10 | README, architecture deck, create GitHub repo, push, tag `dec5-final` |
| 16:15–16:30 | Submit code link, video, deck |

## 7. How to check the system

### 7.1 Quick checks
```bash
cd ~/gasha-leeswa && source .venv/bin/activate
git status && git log --oneline | head -15
.venv/bin/python -m pytest -q
.venv/bin/python -m engine.classify "Wey birrun laki wey photown lilkekew"   # blackmail, high
.venv/bin/python -m engine.classify "Ye sergun photo lakilgn"               # safe
.venv/bin/python -m training.evaluate_gbv
```

### 7.2 Zebegna group test (needs 2 people)
1. `.venv/bin/python -m run_all` (stop other copies first). `FERNET_KEY` set in `.env`.
2. Admin A presses Start on @Zebegna_guardBot privately; member B does not.
3. `/status` in group → Protection On, Delete right Yes, Auto-remove ON.
4. B: `I will kill you tonight` → removed; A gets "🛡 Removed automatically" with ↩️ Restore / ✅ Keep removed / 💜 Help the targeted woman. Try Restore.
5. B: `Wey birrun laki wey photown lilkekew` → removed → Keep removed.
6. B: `her number is 0911-000-123 call her` → removed → Help the targeted woman gives a t.me/QIMEMBot link.
7. B: `you will regret this` → stays; "🔎 Possible concern, please review" with Remove / Keep.
8. B: `hello everyone, the meeting is at 5` → nothing.
9. B replies `/report` to a message → command vanishes; no names shown.

### 7.3 Gasha phone test
`/` shows only food commands → `/start` recipes → secret word → intro → language → forward test messages (e.g. `Mn lebseshal ahun konjit`, `Zare ke class stwechi aychesh sketelsh neber`, `Ye sergun photo lakilgn` should be safe) → summary never shows original words → `/clear` removes everything.

## 8. Prompts for the AI assistant

### 8.1 M5 — PDF, consent, referral, fixes
```
Read AGENTS.md. Use .venv/bin/python. Never read .env.
Task M5 (standalone modules + small fixes; full wiring is the next task):
1. Remove Setaweet 6388 from all content and docs (the Alegnta line closed in
   2025). Keep EWLA 7711 and police 991.
2. Gasha: delete her secret-word message right after it unlocks the menu.
3. Zebegna: admin-only "👁 Show text" button on alerts: sends the flagged text
   privately to that admin and deletes it after 60 s.
4. Engine: add Latin spellings egelshalehu, egedlshalehu, emetashalehu,
   egodashalehu (and Ge'ez forms) as threats; add አለበለዚያ / alebeleziya /
   "otherwise" as a condition word. Tests with
   "etach wurejina anagrign alebeleziya egelshalehu" -> threat, high.
5. gasha/report.py: evidence PDF in memory (reportlab, Noto Sans Ethiopic in
   assets/fonts/ with OFL licence; if download fails, give me the link): title,
   time, neutral intro (am+en), per item received time, type, severity,
   SHA-256, text (option: hashes only), escalation timeline, footer with EWLA
   7711 and "This report was created by the person it concerns." Test that
   Ge'ez is in the text layer of a sample PDF made from fictional data.
6. gasha/referral.py: httpx client POSTing the JSON contract to
   DASHBOARD_URL/api/requests (timeouts + retries); mock_dashboard/server.py
   (stdlib) that validates, prints and lists requests at GET /api/requests.
7. Tests for everything; all pass; update STATUS.md; commit locally
   "M5: PDF, referral client, safety fixes".
```

### 8.2 Wiring — the full Gasha flow
```
Read AGENTS.md. Use .venv/bin/python. Never read .env.
Wire the Gasha flow end to end:
1. /start <code>: if a valid Zebegna handoff code, open the real menu and load
   that evidence into the session (still summary only).
2. After the summary: buttons [📄 Make evidence report] [🤝 Get support]
   [🧹 Clear]. Report: ask text or hashes-only, build the PDF, send it, keep
   nothing.
3. Get support: silent check-in (one tap each): in danger? need (protection /
   medical / counselling / legal)? safe contact method + time window?
   Then consent 1 "Send a support request to a caseworker?" and, only if yes,
   consent 2 "Attach your evidence report?". Build the JSON contract and send
   it with gasha/referral.py; show her the reference number.
4. Everything in content/*.yaml (am+en). Tests for each path (decline at each
   step sends nothing). All pass; commit locally "Gasha full flow".
Then give me the Hana demo script step by step.
```

### 8.3 Final honest test
```
data/gbv/team_messages.csv now has split=test rows written by teammates (never
trained on). Run the evaluation for split=test only: accuracy per type and per
language for both contexts, safe false alarms, and list the mistakes. Add it to
models/RESULTS.md as "Final human test" and commit locally.
```

### 8.4 Adapt to criteria
```
Here are the official criteria: <paste>. For each, tell me have / partly /
missing in our repo with file references, then propose at most 3 changes that
raise the score most within 2 hours. Do not code yet.
```

## 9. Finishing: README, push, submission

**README must have:** problem (with sources), solution, architecture diagram, how to run, safety & privacy design, AI method + results table (with honesty notes), team, roadmap, licence notes for datasets/fonts.

**Create the GitHub repo and push (only at the end):**
```bash
cat .gitignore            # must include .env, .venv, data/raw, models/transformer/, models/gbv_transformer/
git status                # no .env, no 1 GB model folders staged
git grep -n "TOKEN=" -- ':!*.example'   # must find nothing real
# create an empty repo on github.com (no README), then:
git remote add origin https://github.com/<user>/gasha-leeswa.git
git branch -M main
git push -u origin main
git tag dec5-final && git push origin dec5-final
```
Open the repo link in a private browser window to confirm judges can see it (public, or add them).

**Submission (16:15):** code link, demo video (< 3 min, screen + voice, Hana story), architecture deck.

## 10. The pitch deck (most important for judges)

**Tone:** serious, evidence-based, survivor-centred. One idea per slide. Big numbers, few words. Every statistic with its source on the slide.

| # | Slide | Content |
|---|---|---|
| 1 | Title | Gasha Le'Eswa — ጋሻ ለእሷ, "A shield for her". Track 03. Team names. One line: "Local-language AI that protects Ethiopian women online — and connects them to real help." |
| 2 | Hook: Hana | 21-year-old student; ex threatens on Telegram: "pay or I post your photos", posts her number in a campus channel. What can she do today? |
| 3 | The problem | Women receive ~78% of online hate in Ethiopia (CIR); Telegram is the most used social app and, with Facebook, where women face the most online violence; a Shega investigation found 12+ Telegram channels profiting from leaked intimate images |
| 4 | Why existing tools fail | Facebook approved 12 Amharic ads calling for violence (Global Witness); Telegram has no dedicated policy on non-consensual intimate images (BBC) and abusive channels reopen within hours (AI Forensics); tools protect one person at a time and make her read the abuse again; only ~22.5% of women who face violence seek help (EDHS-based study) |
| 5 | Our solution | Two doors, one engine: **Zebegna** guards groups; **Gasha** shields the woman; caseworker dashboard connects her to help |
| 6 | Live demo / video | Hana story end to end (Zebegna removes → Help the targeted woman → Gasha summary → PDF → consent → caseworker) |
| 7 | The AI | Rules that understand Amharic grammar + transliteration augmentation (0.318 → 0.775 on Latin-script Amharic) + small trained models; offline; context-aware (sensitive in private, careful in public); transformer tested and rejected on evidence |
| 8 | Results (honest) | Table from section 4 + final human test; what we're still weak at |
| 9 | Safety & privacy by design | Disguise, summary-only (zero-trauma), no storage, /clear, encryption, two consents, admin review, private reporting, minimal referral data, not E2E and we say so |
| 10 | Inclusion | Amharic (Ge'ez + Latin letters) + English; works inside Telegram, no new app; friend/helper mode; roadmap: Afaan Oromoo, Tigrinya, USSD, voice |
| 11 | Architecture | Diagram from section 2 |
| 12 | Impact & partners | EWLA (free legal aid; 300,000+ women served), universities' gender offices (Zebegna for campus channels), media houses, UN Women, MiNT, Enat Bank, Ethio telecom (USSD), CIR (research data) |
| 13 | Sustainability / business | Free forever for survivors. Zebegna Pro for large channels, universities and media (dashboard, analytics, multi-group) → funds the free service; grants and CSR; government partnership for scale |
| 14 | Roadmap | Pilot (1 campus + EWLA) → data partnership & native-speaker review → Afaan Oromoo/Tigrinya + USSD + voice → transformer when real data grows → NCII image hashing |
| 15 | The ask | Pilot partners, data partnership, mentorship; "Women shouldn't have to leave the internet to be safe." |

**Demo video script (< 3 min):** 0:00 problem in one sentence → 0:15 Zebegna removes Hana's doxxing post, admin gets alert → 0:45 Help the targeted woman link → 1:00 Gasha disguise + secret word → 1:20 forward messages → summary (no abuse shown) → 1:50 evidence PDF → 2:10 consent → caseworker dashboard receives case → 2:40 /clear → closing line.

**Q&A preparation:**
- *Is it end-to-end encrypted?* No — Telegram bot chats aren't; we minimise data: nothing stored, summary only, /clear, local AI, consent before anything leaves.
- *False accusations?* Zebegna only auto-removes clear serious cases; everything else goes to human admins; admins can restore; reporters stay anonymous.
- *How accurate?* Show the honest table and the final human test; name the weak spots.
- *Why not a big model?* We tested one: with ~550 examples the 4 MB model matched or beat the 1 GB one and runs on any laptop offline.
- *Who receives referrals?* Partner caseworkers (e.g. EWLA) via the dashboard; demo uses fictional cases; next step is a pilot agreement.
- *Afaan Oromoo?* Not yet — we won't ship a language we can't check; the design adds languages with native partners.

**Sources for slides**
- CIR via AFP (78%): https://www.legit.ng/business-economy/technology/1594648-normalised-invisible-online-abuse-targets-ethiopian-women/
- CIR report: https://www.info-res.org/app/uploads/2024/11/CIR_Silenced-Shamed-and-Threatened.pdf
- Telegram & women in Ethiopia (GenderIT): https://www.genderit.org/node/5489
- Shega investigation (Addis Insight): https://addisinsight.net/2026/06/02/silenced-by-design-how-technology-facilitated-gender-based-violence-is-reshaping-womens-digital-lives-in-ethiopia/
- Global Witness: https://globalwitness.org/en/campaigns/digital-threats/ethiopia-hate-speech
- BBC on Telegram (via BHRRC): https://business-humanrights.org/en/latest-news/telegram-allegedly-used-to-harass-shame-blackmail-women-incl-company-comment
- AI Forensics (channels reopen): https://aiforensics.org/uploads/NCII%20Telegram%20-%20Harassment%20As%20Infrastructure.pdf
- Help-seeking 22.5%: https://ngdc.cncb.ac.cn:443/openlb/publication/OLB-PM-34953493
- EWLA: https://ewla-et.org/about-us/
- Setaweet Alegnta (closed 2025): https://setaweet.com/projects/alegnta
- AfriHate: https://arxiv.org/abs/2501.08284 · Amharic hate speech dataset: https://huggingface.co/datasets/uhhlt/amharichatespeechranlp
