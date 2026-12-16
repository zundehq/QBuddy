# Cards and IBM's hardware

Both go through [zunde](https://github.com/zundehq/zunde)'s gateway, which lets each card, edit and job through once,
and records it. In a terminal here, where `qbuddy` is ready:

**zunde**, once: its checkout at `~/zunde`, and the Rust toolchain from [rustup](https://rustup.rs)

```
git clone https://github.com/zundehq/zunde.git ~/zunde && git -C ~/zunde checkout b362047
rustup toolchain install 1.100.1 --profile minimal
qbuddy zunde build
```

**Cards**, written by a model on your own key, up to a daily limit you set

```
qbuddy model             # Anthropic's Claude, or: qbuddy model openai --name MODEL --price IN OUT
qbuddy key model         # its key, kept in zunde's vault
qbuddy cards --daily-usd 1
```

**Jobs on IBM's hardware**, on your own IBM Quantum plan; then turn on **QBuddy: Hardware** in the settings

```
qbuddy key ibm
qbuddy hardware --instance CRN --ceiling 120
```

[Getting started](https://github.com/zundehq/QBuddy/blob/main/docs/getting-started.md) says what each costs, and what
QBuddy never does.
