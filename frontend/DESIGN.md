# Design direction

**Thesis: a sentence, on silk, becomes a finished piece of work.** The product is an agent, so the first screen
is the agent: a greeting, one field, and the teacher's own day. The portal pages stand behind it.

## Scene
A teacher at a bright classroom window before the 08:40 bell; later, the same screen on a projector. Hence light,
high contrast, large type. Nothing depends on pale grey on white.

## Material
- **Silk is the agent's body.** One WebGL cloth, pearl white with a morning tint (cool sky in the folds, apricot on the
  ridges). It explains state: almost still when idle, rippling with the real microphone level when listening, flowing while
  working, one bright wave when the server confirms a save. It never sits behind body text at full strength.
- **Porcelain** surfaces: white, lit from above, with ink-tinted shadows that have an offset. Glass only where something
  really passes underneath: the header, the dock.
- **Lacquer** for the one primary action on screen: deep ink blue with a bright upper edge.
- **No letter and no logo.** The first navigation item, "AI agent", leads home. While the agent works, a small drop cut from the live silk moves beside the current step; nothing stands beside finished replies.

## Colour
Ink `#10162b` for text, ink blue `#2742b8` for the agent and selection only. States: garnet = absent, amber = late, sea = excused,
quiet ink = present, green = saved. No violet, no gradient text, no coloured halos.

## Type
Hanken Grotesk variable, bundled. Chosen from eight families set in Azerbaijani: Figtree, Mona Sans, Instrument Sans and
Golos have no real ə in their web files. Scale 13 / 15 / 17 / 21 / 28 / 60. Numbers are tabular.

## Signature
**The inked sentence.** An approval card opens with the teacher's sentence set large, and the words the agent acted on
(pupils, classes, the day) are inked. The teacher sees in one glance what was understood. Below it, a matrix of pupils by lesson,
not a table per lesson.

## Motion
- Command field travels from the middle of home to the foot of the conversation (View Transition).
- Steps appear as they arrive; the current one carries the drawing ə.
- The card unfolds once; inked words are underlined in reading order.
- Saving: the button waits, and only the server's answer turns the foot of the card green, draws the tick, sends the wave through
  the silk and fills the lessons in the header.
- 150-250 ms for controls, 500-700 ms for the card. Reduced motion: one still frame of silk, opacity changes only.

## Rules
- One primary button in view per card. A label always says what will happen and how much: "4 dərsi yadda saxla".
- Unsaved values say "Yadda saxlanmayıb". Green appears only after the server's answer.
- No demo banner, no emoji, no invented numbers, no kicker labels above headings.
