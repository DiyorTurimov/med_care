# Запуск, выпуск и откат Family Health

## Локальный запуск

Нужны Python 3.11+, PostgreSQL 16 и Node.js 24. Создайте локальную базу medcare_db и отдельную роль medcare_user. Переменные и placeholders находятся в [backend/.env.example](backend/.env.example).

```bash
cd backend
python -m venv .venv
. .venv/bin/activate
python -m pip install --require-hashes -r requirements.txt
alembic upgrade head
uvicorn medcare.main:create_app --factory --host 127.0.0.1 --port 8181 --workers 1
```

Во втором терминале выполните `cd frontend && npm ci && npm run dev`. С включённым MEDCARE_DEV_LOGIN и выключенным воркером адрес `http://localhost:5173/?dev_login=1` открывает локальный синтетический аккаунт. Режим доступен только в development и требует локальной PostgreSQL и localhost origin.

## Telegram, HTTPS и выпуск

1. Создайте отдельного бота в BotFather и задайте MEDCARE_BOT_TOKEN и MEDCARE_BOT_USERNAME без @. Токен храните в приватном окружении.
2. Привяжите Mini App в BotFather к итоговому HTTPS origin. Его же укажите в MEDCARE_WEB_ORIGIN. Воркёр устанавливает постоянную кнопку меню при запуске. [Документация Telegram Mini Apps](https://core.telegram.org/bots/webapps)
3. Выделите отдельный виртуальный хост и TLS-сертификат. Перед согласованным reload выполните `nginx -t`. Используйте [шаблон Nginx](deploy/medcare.nginx.conf.example) и отдельный сервис MedCare.
4. Соберите статику вне VPS через `npm ci && npm run build`. Workflow CI тестирует и собирает архив через deploy/package-release.sh. Push в main может опубликовать сборку для автозагрузки VPS.
5. Снимите замеры RAM/PSS, CPU, swap, свободного места и числа соединений PostgreSQL при работающем сервисе проката. Проверьте порт 127.0.0.1:8081. Подготовьте шифрованную копию medcare_db и восстановите её в отдельной тестовой базе по [инструкции эксплуатации](deploy/README.md).
6. После отдельного согласования установите архив существующим установщиком. Он запускает миграции MedCare и проверяет готовность. Проверьте Mini App и доставку на выделенном тестовом аккаунте.

Репетиция восстановления выполняется в заранее созданной одноразовой базе с отдельным PostgreSQL service. Ключ расшифровки должен оставаться вне VPS.

```bash
set -o pipefail
age --decrypt -i /secure/age-key backup.dump.age |
  PGSERVICE=medcare_restore_test pg_restore --exit-on-error --single-transaction --no-owner
```

## Откат

Старый воркёр может не понимать новые виды повторов и статусы. Проверьте совместимость при репетиции на копии перед выпуском. При несовместимости используйте исправляющую версию либо согласованно восстановите приложение и проверенный снимок базы. Восстановление снимка теряет записи, созданные после него, поэтому сначала сохраните текущую базу. Автоматический downgrade Alembic в production не используйте.
