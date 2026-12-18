# Cards and IBM's hardware

Both go through [zunde](https://github.com/zundehq/zunde)'s gateway, which lets each card, edit and job through once,
and records it. zunde came with this extension: there is nothing more to install.

**Cards**, written by a model on your own key, up to a daily limit you set. **Set up cards** asks three things in a
terminal here:

1. who writes the cards: Anthropic's Claude, or OpenAI's GPT
2. the most cards may cost in a day: $1 unless you say otherwise
3. that provider's key, typed where it is not shown, and kept in zunde's vault

**Jobs on IBM's hardware**, on your own IBM Quantum plan. **Set up IBM's hardware** asks for:

1. your IBM Quantum key
2. your instance's CRN, from the instance's page at [quantum.cloud.ibm.com](https://quantum.cloud.ibm.com)
3. a ceiling of QPU time in any 28 days: 120 seconds unless you say otherwise

Then turn jobs on under **QBuddy: Cards and hardware**. Each job is sent only after your yes.

The first of the two also builds what cards and jobs run in, once, with Podman: a few minutes.

The same from any terminal: `qbuddy key model` and `qbuddy key ibm`.
[Getting started](https://github.com/zundehq/QBuddy/blob/main/docs/getting-started.md) says what each costs, and what
QBuddy never does.
