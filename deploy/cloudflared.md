# МрояБот через Cloudflare Tunnel

Понадобятся домен с DNS в Cloudflare, Docker Engine 25+ и Docker Compose 2.24.4+ на сервере. Ниже приведены команды для Linux. Используется туннель с управлением через [панель Cloudflare](https://dash.cloudflare.com/?to=/:account/tunnels).

Telegram открывает `https://bot.example.com`. Cloudflare обслуживает HTTPS, а контейнер `cloudflared` перенаправляет запросы на `http://miniapp:8080` в отдельной сети Docker. Порт 8080 на хосте не публикуется. Если исходящий трафик ограничен, разрешите подключения к [узлам Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/tunnel-with-firewall/) по UDP и TCP на порт 7844.

## 1. Создайте туннель

1. В Cloudflare откройте **Networking → Tunnels → Create a tunnel**. Если доступен выбор коннектора, выберите **Cloudflared**.
2. Назовите туннель, например `mroyabot`, и нажмите **Create Tunnel**.
3. Выберите **Docker**. Из показанной команды скопируйте только значение после `--token`. Контейнер запустит Compose. Оставьте страницу открытой до подключения.

## 2. Настройте и запустите сервисы

В корне проекта скопируйте `.env.example` в `.env` только при первой установке. Сохраните существующие `TELEGRAM_BOT_TOKEN` и `TELEGRAM_ADMIN_ID` или заполните их. Добавьте или обновите строки ниже. Замените домен и значение токена своими.

```dotenv
WEBAPP_URL=https://bot.example.com
CLOUDFLARE_TUNNEL_TOKEN=вставьте_токен_туннеля
COMPOSE_FILE=docker-compose.yml:compose.miniapp.yml:compose.cloudflared.yml
MROYABOT_IMAGE=mroyabot:0.0.0-local
```

Укажите `WEBAPP_URL` без пути. Порядок файлов важен — последний файл отменяет публикацию порта для Nginx. Compose передаёт токен только контейнеру `cloudflared` через файл `/run/secrets/tunnel_token`. Не публикуйте `.env` и не передавайте токен в чат.

Для сборки из исходников выполните в каталоге проекта

```sh
chmod 600 .env
docker compose -f docker-compose.yml -f compose.build.yml build web &&
docker compose config --quiet &&
docker compose up -d
docker compose ps
docker compose logs --tail=30 cloudflared
```

Если используете готовый образ с поддержкой Mini App, уберите строку `MROYABOT_IMAGE` для локальной сборки и выполните `docker compose pull && docker compose up -d`. Для следующих запусков достаточно `docker compose up -d`.

## 3. Опубликуйте приложение

Когда коннектор подключится, нажмите **Continue**. В настройках туннеля откройте **Routes → Add route → Published application**.

| Поле | Значение для примера |
|---|---|
| Subdomain | `bot` |
| Domain | `example.com` |
| Path | Оставьте пустым, чтобы передавать интерфейс и API |
| Service URL | `http://miniapp:8080` (тип HTTP, адрес `miniapp:8080`) |

Нажмите **Add route**. Имя хоста должно совпадать с доменом в `WEBAPP_URL`. Адрес `localhost` внутри коннектора указывал бы на сам коннектор.

Для этого хоста не включайте дополнительный вход через Cloudflare Access или интерактивные проверки браузера. Приложение проверяет подпись Telegram. Если в зоне настроено принудительное кеширование, исключите `/api/*`, `/health` и `/ready` через **Cache Rules → Bypass cache**. Не записывайте заголовок `Authorization` в журналы.

## 4. Проверьте подключение

- Статус туннеля в Cloudflare должен быть **Healthy**, а `docker compose ps` должен показывать `web` и `miniapp` как `healthy`. Туннель ждёт успешного ответа `/ready` от `miniapp`. При ошибке проверьте доступность Redis, SQLite и наличие сборки WebApp в образе.
- Откройте домен в обычном браузере. Должна появиться подсказка о запуске через Telegram. Запрос `curl -i https://bot.example.com/api/routes` без данных Telegram должен вернуть HTTP 401.
- Отправьте боту `/start` и нажмите «Открыть приложение». Проверьте поиск рейсов и список подписок.

При ошибке **502** проверьте адрес сервиса и `docker compose logs --tail=50 miniapp cloudflared`. При ошибке **1033** проверьте состояние коннектора и исходящий доступ к Cloudflare. После замены токена в `.env` пересоздайте коннектор командой `docker compose up -d --force-recreate cloudflared`.

Чтобы отключить туннель, удалите опубликованный маршрут в Cloudflare и выполните `docker compose down` до изменения `COMPOSE_FILE`. Тома с данными сохранятся. Уберите из `.env` строки `COMPOSE_FILE` и `CLOUDFLARE_TUNNEL_TOKEN`, затем запустите нужный режим из [README](../README.md).
