# Changelog

Формат — [Keep a Changelog](https://keepachangelog.com/), версії — [SemVer](https://semver.org/).

## [1.6.0] — 2026-12-04

### Changed

- `devflow` 1.2.0 → **1.3.0**: запобіжник fail-closed і на рівні запуску.
  PreToolUse-хук (secrets guard, git-гейт, формат коміту) має
  `"onFailure": "block"`: якщо Python не стартує, хук падає чи виходить за
  `timeout`, Edit/Write/Bash блокуються, а не проходять без перевірки.
  UserPromptSubmit і PostToolUse лишаються fail-open. `engines`:
  `claude-code >=2.1.323` — старші версії плагін пропускають. Новий тест.

## [1.5.0] — 2026-12-04

### Changed

- `devflow` 1.1.0 → **1.2.0**: сесію не закривають без питання. `begin` після
  етапу питає «Close the session now?» і запускає `wrap` лише після «так»;
  `wrap` сам питає те саме, якщо його не викликав користувач (`/wrap`, «wrap»),
  зокрема після `begin` чи нагадування про розмір контексту. Причина: `wrap`
  комітить, а з політиками `branch`/`full` ще й пушить. Новий тест.

### Removed

- `block-env-writes`: devflow ловить усі 10 його кейсів, тож плагін дублював
  захист. У `marketplace.json` — `renames` → `null`, Claude Code прибере ключ
  у тих, хто його ставив.

## [1.4.0] — 2026-12-04

### Changed

- `devflow` 1.0.0 → **1.1.0**: швидкість. Хук на кожен Read/Grep/Glob додавав
  ~0.8 с на виклик (медіана Read 0.04 → 0.88 с за транскриптами 03–04.12).
  - `pre_tool` більше не ловить Read, Grep, Glob; лишились Edit, Write,
    MultiEdit, NotebookEdit, Bash. Захист читання секретів — permission
    deny-правила; готовий список у README devflow, `protect`-глоби
    дублюються як `Read(...)` deny у проєкті.
  - `context_guard` на PostToolUse — лише після Bash, Agent, Task, WebFetch
    (було — після кожного інструмента). На UserPromptSubmit без змін.
  - Новий тест: жоден хук не має matcher-а на Read/Grep/Glob.

## [1.3.0] — 2026-12-03

### Removed

- `tax-navigator-toolkit`: плагін під один продукт, ніде не встановлений; його
  копії живуть у самому проєкті. У `marketplace.json` — `renames` → `null`,
  тож у тих, хто його ставив, Claude Code прибере ключ із налаштувань.

### Added

- Новий плагін `devflow` **1.0.0**. Замінює хуки й скіли, які дублювались між
  проєктами. Конфіг на проєкт — `.claude/devflow.json` (є дефолти).
  - Хуки (Python 3, лише stdlib): `secrets_guard` (файлові тулзи, Bash і вміст
    записів; fail closed), `git_gate` (політики `ask`/`commit`/`branch`/`full`,
    лише `ask` або мовчання; fail closed), `commit_format` (Conventional Commits,
    ASCII, без body, без `--no-verify`, трейлер із реальною моделлю з транскрипту),
    `context_guard` (разове нагадування на `soft`/`hard`), `interim_text`
    (нагадування «мовчки між викликами» і вступ на `begin`).
  - Скіли: `begin`, `wrap`, `new-project` (із шаблонами), `audit-setup`
    (`scripts/audit.py`). Агенти: `explorer`, `diff-reviewer`, `ro-reviewer`.
  - Тести: `plugins/devflow/tests/test_hooks.py`.
- `LICENSE` (MIT) у корені репозиторію.

### Changed

- CI: матриця `plugin-validate` містить `devflow`; крок з тестами хуків тепер
  запускає й `tests/test_*.py`, а не лише `hooks/test-*.sh`.

### Removed

- Поле `email` з `owner` і з усіх `author` у `marketplace.json` та в `plugin.json`
  обох існуючих плагінів. Версії існуючих плагінів не змінено.

## [1.2.1] — 2026-08-05

### Fixed

- `tax-navigator-toolkit` 1.1.0 → **1.1.1**. Гілковий гейт `pre-commit-gate` не
  бачив гілки в репозиторії без жодного коміта: `git rev-parse --abbrev-ref HEAD`
  на ненародженій гілці падає, і хук читав це як «гілку визначити не вдалось» —
  тобто найперший коміт у свіжому репо йшов повз гейт саме там, де гейт
  найпотрібніший. Запасний шлях — `git symbolic-ref`.

  Дірку сховала власна фікстура тесту: вона засіває коміт, а засіяний коміт
  потребує git-ідентичності. Локально вона є, у CI — нема, тож засів мовчки не
  спрацьовував і кейс «коміт у master» ставав зеленим ЧЕРЕЗ дірку, а не через
  справність. Це і є причина червоного CI на 1.1.0. Ідентичність тепер із
  прапорців, і два нові кейси комітять у репо, де її нема зовсім: 24 → 26 кейсів.

## [1.2.0] — 2026-08-05

### Changed

- `tax-navigator-toolkit` 1.0.0 → **1.1.0**. `pre-commit-gate` отримав два чеки,
  яких не було при публікації: коміт напряму в `master`/`main` і message без
  трейлера `Co-Authored-By`.

  Другий чек — висновок із власної поломки. Атрибуція в Claude Code керується
  налаштуванням, але воно лише кладе інструкцію в контекст моделі, а інструкцію
  можна проґавити: два коміти пішли без трейлера при живому налаштуванні.
  Механічна перевірка дивиться на сам факт трейлера, не на імʼя моделі —
  воно змінюється разом із `/model`, і прив'язка до нього ламала б гейт.
  Коміти, чиє повідомлення не в команді (редактор, `--amend --no-edit`,
  `-C HEAD`), не чіпаються: трейлера там нема за побудовою.

  Сюїта `test-pre-commit-gate.sh` — 12 → 24 кейси; кожен новий чек перевірений
  мутацією (зламаний гейт валить від 2 до 3 кейсів).

## [1.1.0] — 2026-08-03

### Added

- `tax-navigator-toolkit@1.0.0` — два command-и (`scaffold-rule`,
  `scaffold-scenario`), три скіли (`add-source-domain`, `scenario-tests`,
  `feature-ship`) і три хуки (`layer-boundary`, `pre-commit-gate`,
  `block-env-writes`). Витягнутий не з уяви, а з заміру: спершу та сама фіча
  зроблена руками, і в плагін пішло рівно те, що виявилось повторюваним.

### Changed

- CI ганяє **всі** `hooks/test-*.sh` кожного плагіна, а не одне зашите імʼя.
  Доти набір із трьох сюїт мовчки не запускався б, і бейдж усе одно був би
  зелений — це гірше за плагін узагалі без тестів.

### Added

- `block-env-writes` — `PreToolUse`-хук, блокує запис у `.env*` через шелл
  (redirect/tee/cp/sed-i/`$IFS`/inline-інтерпретатор).
