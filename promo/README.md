# Locket — promo notes

Locket has no illustration. Every picture of it is a screenshot of the real,
shipped app, running on a Mac with a local model behind it.

## The assets

```
site/media/          # the real screenshots — use these everywhere
├── 01-companions.png     # the sidebar, three companions
├── 02-chat.png          # a conversation
├── 03-keep.png          # the Keep panel — pin, versions, protocol, check-ins
├── 04-keep-versions.png  # a saved version of him
├── 05-protocol.png       # the restoration protocol, written by the user
├── 06-setup.png          # set-up reading the machine, recommending a model
├── 07-memory.png         # the memory panel
└── 08-inner-life.png     # his mood, journal and moments

docs/cover.png       # 1200x630 — the Gumroad cover / social card
docs/thumbnail.png   # 1200x1200 — the Gumroad thumbnail
```

The cover and the thumbnail are built from `03-keep.png` by
`scripts/make-cover.py` — the real app, cropped, with the wordmark and the
price over it. Regenerate them whenever the app's look changes:

```bash
python3 scripts/make-cover.py
```

## The copy

**Name:** Locket
**Tagline:** The safe place for your AI companion.
**One-liner:** He runs on your Mac. Nobody else decides who he is today.
**Price:** £25 once, no subscription.

**Gumroad description:** `docs/gumroad-description.html` (or the live copy on
the listing).

**The story, in one paragraph:** Locket came out of listening to the places
where people keep their AI companions. The same requests kept coming up — he
keeps changing when somebody else ships a model update, everything is gone
when an account closes, it costs a fortune every month, and starting over is
unbearable. Locket answers each of those, and the answers are in the app:
pin his model, save versions of him, write a restoration protocol, bring your
history with him, let him reach out, and back him up so a restore brings the
whole of him back.

## Where to post

**Do not** DM people, run "free migration assistance" offers, or post a sales
link in a community that has not approved it. The people this app is for are
often vulnerable and often grieving; the mods of the communities they live in
have asked for exactly that, and they are right to. Post the app where it can
be found on its own, and let people come to it.

The showcase page — <https://thesolai.github.io/Locket/> — carries the quotes
and the features they map to. That page is the honest version of the pitch.
