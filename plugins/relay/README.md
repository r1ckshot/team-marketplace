# relay

Claude Code віддає дрібну, чітко описану задачу (docstrings, тести одного модуля, lint) безкоштовному зовнішньому
coding CLI й читає лише diff, який пройшов перевірки.

## Встановлення

```
/plugin install relay@team-marketplace
```

Потрібні `python`, `git`, `gh` і хоча б один CLI:

| Сервіс | Встановити | Логін | Дані |
|---|---|---|---|
| opencode (безкоштовні моделі Zen) | `npm i -g opencode-ai` | не потрібен | без тренування |
| GitHub Copilot CLI | `winget install GitHub.Copilot` | `relay.py login copilot` | невідомо, тому лише публічний код |

Далі скажи Claude «set up relay»: скіл покаже стан і запитає, які сервіси підключити.

## Що захищає дані

- CLI запускається з порожнім профілем, тому не бачить `~/.claude`, `AGENTS.md`, skills.
- Перед першим запуском (і після кожного оновлення) relay спрямовує CLI на локальну фейкову модель і перевіряє, що в
  запитах немає особистих рядків. Не пройшло: CLI не отримує задач.
- Відправляються лише файли задачі з `HEAD`; `.env`, ключі, `.relayignore` і секрети в тексті блокують запуск.
- Так само блокують запуск email, публічні IPv4, телефони з `+` і IBAN у спеку чи файлах (заглушки на кшталт
  `user@example.com`, `noreply@…` і локальні адреси проходять). Імена та адреси шаблоном не впіймати: вони у `scrub.txt`.
- Приватні й публічні репозиторії однаково можуть використовувати всі lanes. Лише проєкт із `"class": "sensitive"` у
  `.claude/relay.json` обмежений моделями без тренування.

Це запобіжник, а не sandbox: заборону читати диск і запускати команди виконує сам CLI, а команда `verify` запускає
написаний моделлю код на твоїй машині ще до того, як ти його прочитав.

## Налаштування

- `RELAY_HOME`: дані relay. Без змінної це приватна папка без імені користувача в шляху
  (`C:\ProgramData\relay-<код>`, на Linux/macOS `/var/tmp/relay-<код>`, яку система може чистити). Своя папка має бути
  поза профілем користувача: модель бачить шлях. Всередині: `scrub.txt` (особисті рядки), `config.json`
  (`{"disabled": ["zen-hy4"]}`), `usage.jsonl`, `runs/`.
- `<project>/.claude/relay.json`: `{"enabled": true, "class": "sensitive", "verify": "<команда>"}`.
- `<project>/.relayignore`: файли, які ніколи не відправляти.

## Нічна черга

`TASKS.md` у корені проєкту, один рядок на задачу:

```
- [ ] T1 Add docstrings | files: a.py | verify: python -m unittest | tier: A
```

Для публічного репо скопіюй `templates/relay-night.yml` у `.github/workflows/`, увімкни в Settings → Actions → General
«Allow GitHub Actions to create and approve pull requests» і запусти workflow вручну. За запуск до 3 задач; пройдені
стають PR з міткою `relay`, звіт лежить у summary запуску. Модельний код (`verify`) виконується в job без права запису.
Мерджить тільки людина; PR, відкриті через `GITHUB_TOKEN`, не запускають інші workflow.

## Команди

`relay.py run <spec.md>` · `night` · `publish <dir>` · `status` · `check` · `login <opencode|copilot>` · `discover`
