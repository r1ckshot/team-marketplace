# team-marketplace

## Що це

Публічний marketplace плагінів для Claude Code. Не курсовий контент (доки й
нотатки курсу лишаються приватними) — власні, незалежно написані інструменти,
які можна поставити в будь-який проєкт, будь-яким стеком.

## Як додати у Claude Code

```
/plugin marketplace add r1ckshot/team-marketplace
```

Потім інсталюй конкретний плагін зі списку нижче, наприклад:

```
/plugin install devflow@team-marketplace
```

Те саме з терміналу (зручно для devcontainer `postCreateCommand`):

```
claude plugin marketplace add r1ckshot/team-marketplace
claude plugin install devflow@team-marketplace
```

Без SSH-ключа GitHub на машині (часто в контейнері) задай `CLAUDE_CODE_PLUGIN_PREFER_HTTPS=1`, інакше встановлення з `/plugin` і оновлення падають.

Оновити до нової версії: `/plugin marketplace update team-marketplace` у сесії або `claude plugin update devflow@team-marketplace` у терміналі. Нова версія приходить, лише коли змінився `version` плагіна.

Вимоги `devflow`: `python3` у `PATH` (лише stdlib) і `git`. Деталі та конфіг — у [README плагіна](./plugins/devflow/README.md).

Щоб плагін підхопився в усіх контриб'юторів проєкту автоматично — заком'ти
в `.claude/settings.json` проєкту:

```json
{
  "extraKnownMarketplaces": {
    "team-marketplace": {
      "type": "github",
      "repo": "r1ckshot/team-marketplace"
    }
  }
}
```

## Список плагінів

| Плагін | Що робить | Версія |
|---|---|---|
| [block-env-writes](./plugins/block-env-writes) | Блокує запис у `.env*` через шелл (redirect/tee/cp/sed-i/`$IFS`/inline-інтерпретатор) | 1.0.0 |
| [tax-navigator-toolkit](./plugins/tax-navigator-toolkit) | Тримає продукт, побудований на цифрах, чесним: цифра з джерела до тесту, наскрізний зріз через усі 10 місць реєстрації, еталони з мутаційною перевіркою, гейт перед комітом і межа шарів у момент запису файлу | 1.1.1 |
| [devflow](./plugins/devflow) | Запобіжники й робочий процес на проєкт: secrets-guard (файли, шелл, вміст), git-гейт із політиками `ask`/`commit`/`branch`/`full`, перевірка формату коміту з реальною моделлю в трейлері, нагадування про розмір контексту; скіли `begin`, `wrap`, `new-project`, `audit-setup` і три агенти-рев'юери. Конфіг: `.claude/devflow.json` | 1.0.0 |

## Супровідники

`r1ckshot` — єдиний мейнтейнер, автор кожного плагіна в `author`-полі
`marketplace.json`.

## Як контриб'ютити

1. Прочитай [SECURITY.md](./SECURITY.md) до PR — плагін виконується з повними
   правами юзера, без sandbox.
2. Один плагін — одна тека в `plugins/<name>/`, зі своїм `README.md`.
3. Версія в `plugins/<name>/.claude-plugin/plugin.json` мусить збігатись із
   записом у корені `.claude-plugin/marketplace.json` — це перевіряє CI.
4. CI (`.github/workflows/validate-plugins.yml`) валідує кожен плагін через
   `claude plugin validate` на кожен PR.

## Контакти

[GitHub Issues](https://github.com/r1ckshot/team-marketplace/issues) — питання і пропозиції плагінів. Вразливості — лише приватно, див. [SECURITY.md](SECURITY.md).
