"""The Ukrainian texts: the same keys and placeholders as en.py."""

from __future__ import annotations

from typing import Final

from app.bot.i18n.glyphs import PIG

UK: Final[dict[str, str]] = {
    "language.question": "Обери мову",
    "language.done": "Готово: тепер говорю з тобою українською. /language змінить мову.",
    "menu.agents": "Підключити ШІ-помічника",
    "menu.language": "Змінити мову",
    "menu.login": "Отримати посилання для входу",
    "menu.name": "Змінити імʼя",
    "menu.new": "Створити задачу",
    "menu.notify_settings": "Налаштувати сповіщення",
    "menu.tasks": "Задачі, призначені мені",
    "menu.token": "Отримати ключ для помічника",
    "start.greeting": (
        "Привіт! Це {app}, трекер задач {team}. Паролів тут немає: я "
        "впізнаю тебе через Telegram.\nНатисни «Поділитися номером» унизу чату. Я звірю твій "
        "номер телефону зі списком команди. Якщо ти в списку, впущу одразу; якщо ні, спитаю "
        "адміна трекера й напишу тобі тут."
    ),
    "start.in": (
        "Привіт, {name}! Ти в команді. Натисни кнопку нижче, а в браузері - «Увійти». Пароль "
        "не потрібен. Цей браузер запамʼятає тебе на {days} днів.\nКнопка діє {minutes} "
        "хвилин. Щоб отримати нове посилання, надішли сюди /login. /tasks показує твої "
        "задачі, /new створює нову."
    ),
    "start.admin": " Ти адмін: тобі доступні /approve, /allow і /admins.",
    "start.open_tasks": "На тебе вже чекають відкриті задачі: {count}. /tasks покаже їх.",
    "access.pending": (
        "Адмін трекера ({admins}) ще не відкрив тобі доступ. Тобі нічого робити не "
        "треба: напишу тут, щойно це станеться."
    ),
    "access.disabled": "Твій доступ вимкнено. Якщо це помилка, напиши адміну.",
    "access.unknown": "Спершу надішли /start: мені треба знати, хто ти.",
    "access.not_admin": "Ця команда лише для адмінів.",
    "access.not_active": "Твій доступ неактивний.",
    "access.approved": (
        "Тобі відкрили доступ до {app}. Натисни кнопку нижче - я надішлю "
        "посилання для входу. Пароль і пошта не потрібні: вхід тут через Telegram."
    ),
    "contact.not_own": "Поділись саме своїм контактом: кнопка нижче.",
    "contact.bad_phone": "Не можу прочитати цей номер. Попроси адміна трекера додати тебе вручну.",
    "contact.conflict": (
        "Цей номер уже привʼязаний до іншого акаунта. Напиши адміну трекера - він розбереться."
    ),
    "contact.in": (
        "Ти в команді, {name}. Посилання для входу - у наступному повідомленні. Пароль "
        "не потрібен: вхід тут через Telegram."
    ),
    "contact.thanks": (
        "Дякую, {name}. Твого номера ще немає в списку команди, тож я написав адміну трекера "
        "({admins}). Тобі нічого робити не треба. Коли доступ відкриють, я надішлю сюди "
        "кнопку «Отримати посилання для входу»."
    ),
    "admin.request": "{who} просить доступ; /approve {phone}",
    "admin.request_ms": "{who} просить доступ через Microsoft; /approve {email}",
    "button.get_link": "Отримати посилання для входу",
    "button.share_phone": "Поділитися номером",
    "button.open_tasks": "Відкрити задачі в браузері",
    "button.open_task": "Відкрити задачу",
    "button.open_task_n": "Відкрити {id}: {title}",
    "login.hint": (
        "Це посилання і є вхід, пароль не потрібен. Відкрий його й натисни «{button}» - "
        "браузер запамʼятає тебе на {days} днів.\nДіє {minutes} хвилин на всіх пристроях. На "
        "компʼютері відкрий те саме посилання з чату. Нікому не пересилай."
    ),
    "login.sign_in": "Вхід: {url}",
    "page.continue": "Увійти",
    "page.sign_in.title": "Вхід",
    "page.sign_in.text": (
        "Натисни «{button}» - і цей браузер запамʼятає тебе на {days} днів. Пароль не потрібен."
    ),
    "page.expired.title": "Посилання не діє",
    "page.expired.text": (
        "Посилання для входу живуть недовго, і це вже застаріло - нічого не зламалось."
    ),
    "page.expired.press": (
        "Натисни кнопку нижче. Якщо нове посилання не зʼявиться, надішли боту /login."
    ),
    "page.expired.button": "Отримати нове посилання в Telegram",
    "page.no_bot": "Telegram-бот команди ще не підключений: напиши адміну.",
    "page.not_approved.title": "Доступ ще не схвалено",
    "page.not_approved.text": (
        "Адмін трекера ще не відкрив тобі доступ. Зараз нічого робити не треба. Коли бот "
        "напише в Telegram, натисни «Отримати посилання для входу»."
    ),
    "page.not_approved.button": "Відкрити бота",
    "page.ms.back": "Назад до входу",
    "page.ms.failed.title": "Вхід не завершився",
    "page.ms.failed.text": (
        "Вхід через Microsoft перервався або тривав надто довго. Почни знову зі сторінки входу."
    ),
    "page.ms.domain.title": "Це не акаунт компанії",
    "page.ms.domain.text": (
        "Домен цього акаунта не належить компанії. Увійди своїм робочим акаунтом Microsoft."
    ),
    "page.ms.taken.title": "Підключено інший акаунт Microsoft",
    "page.ms.taken.text": (
        "До твого профілю вже підключено інший акаунт Microsoft. Увійди ним або попроси "
        "адміна його змінити."
    ),
    "page.ms.waiting.text": (
        "Адмін трекера ще не відкрив тобі доступ. Зараз нічого робити не треба: коли "
        "відкриє, увійди через Microsoft ще раз."
    ),
    "token.text": (
        "Твій ключ для ШІ-помічника і командного рядка (API-токен). Для входу на сайт "
        "надішли /login, а не ключ. Показую лише один раз: збережи його зараз. Будь-хто, у "
        "кого він є, діє від твого імені.\n"
        "\n"
        "<code>{token}</code>\n"
        "\n"
        "Два рядки для CLI, готові до вставки:\n"
        "<pre>TASKS_URL={url}\n"
        "TASKS_TOKEN={token}</pre>\n"
        "Мітка: {label}. Якщо загубиш, надішли /token ще раз і отримаєш новий."
    ),
    "tasks.empty": "Зараз на тобі немає відкритих задач. Насолоджуйся тишею.",
    "tasks.header_one": "Твої відкриті задачі на дошці {board} ({total}):",
    "tasks.header": "Твої відкриті задачі ({total}):",
    "tasks.more": "...і ще {count} на сайті: {url}/",
    "tasks.from": "від {name}",
    "tasks.asked_header": "Твої доручення ({total}):",
    "tasks.asked_more": "...і ще {count}: {url}",
    "tasks.nobody": "Без виконавця",
    "whoami.id": "Telegram id: {id}",
    "whoami.unknown": "Тебе ще немає в системі: надішли /start.",
    "whoami.name": "Імʼя: {name}",
    "whoami.state": "Доступ: {state}",
    "whoami.role": "Роль: {role}",
    "whoami.notify": "Сповіщення: {mode}",
    "whoami.lang": "Мова: {lang}",
    "whoami.outlets": "Куди: {outlets}",
    "state.pending": "чекає на схвалення",
    "state.active": "відкритий",
    "state.disabled": "вимкнений",
    "role.admin": "адмін",
    "role.member": "учасник",
    "lang.en": "англійська",
    "lang.uk": "українська",
    "lang.ru": PIG,
    "agents.caption": (
        "Твій набір для агента, всередині твій ключ до трекера і MCP.\n"
        "1. Розпакуй куди завгодно.\n"
        "2. Дай папку своєму агенту Claude і скажи: використай цей набір. "
        "Налаштовувати нічого не треба.\n"
        "Нікому його не пересилай: хто його має, діє від твого імені. "
        "Якщо він потрапив до когось іще, скажи адміну."
    ),
    "agents.missing": "Набору для агента на цьому сервері немає. Скажи адміну, будь ласка.",
    "notify.label.mine": "Мої та створені мною",
    "notify.label.all": "Усі задачі",
    "notify.label.off": "Вимкнені",
    "notify.text": (
        "Сповіщення: {current}.\n"
        "{mine} - задачі, де ти серед виконавців або автор.\n"
        "{all} - кожна нова задача, призначення, зміна статусу й коментар на всіх дошках.\n"
        "{off} - бот нічого не надсилає."
    ),
    "notify.usage": (
        "Обери режим кнопкою або командою: /notify_settings mine, "
        "/notify_settings all або /notify_settings off."
    ),
    "notify.answer": "Сповіщення: {label}",
    "notify.outlet.telegram": "Telegram",
    "notify.outlet.teams": "Teams",
    "notify.outlet.both": "Telegram і Teams",
    "notify.where": "Куди надходять: {current}.",
    "notify.where_answer": "Сповіщення надходять у: {label}",
    "notify.where_gone": "Teams не підключено: сповіщення надходять у Telegram.",
    "name.current": (
        "Твоє імʼя в трекері: {name}.\n"
        "Щоб змінити, надішли /name і нове імʼя: від 2 до 40 символів в одному рядку, "
        "хоча б одна літера."
    ),
    "name.done": "Готово: тепер команда бачить тебе як {name}.",
    "name.bad": "Імʼя має бути від 2 до 40 символів в одному рядку, з хоча б однією літерою.",
    "help.public": (
        "Команди: /agents /attach /language /login /name /new /notify_settings /tasks /token\n"
        "Я розумію лише команди. Надішли /login, щоб отримати посилання для входу без "
        "пароля. /tasks показує твої задачі, /new створює нову. Інші команди з описами є в "
        "меню «/».\n"
        "«Мої задачі» в боті й на сайті - це задачі, призначені тобі; сповіщення в режимі "
        "«Мої та створені мною» приходять і про задачі, де ти автор."
    ),
    "help.admin": " | для адмінів: /approve /allow /admins",
    "approve.usage": (
        "Формат: /approve +380501234567, /approve @username, /approve <telegram id> або "
        "/approve name@company.com (вхід через Microsoft)"
    ),
    "allow.usage": "Формат: /allow +380501234567 або /allow @username",
    "approve.added": (
        "Додав {entry} до списку доступу. Ця людина мені ще не писала; впущу, щойно напише."
    ),
    "approve.no_user": "Людина з Telegram id {id} мені ще не писала.",
    "approve.already": "{name} вже в команді.",
    "approve.done": "{name} тепер у команді, я повідомив.",
    "approve.done_ms": "{name} тепер у команді, входить через Microsoft.",
    "approve.no_email": "Ще ніхто не входив через Microsoft як {email}.",
    "allow.added": "Додав {entry} до списку доступу.",
    "allow.already": "{entry} вже є в списку доступу.",
    "allow.waiting": (
        " {name} чекає на підтвердження. Надішли /approve {entry}, щоб одразу відкрити "
        "доступ. Я напишу про це в чаті."
    ),
    "admins.header": "Адміни:",
    "admins.env_id": "- tg {id} (ADMIN_TELEGRAM_IDS; ще не писав мені)",
    "admins.env_name": "- @{name} (ADMIN_USERNAMES; ще не писав мені)",
    "wizard.board.prompt": "Яка дошка?",
    "wizard.now_board": "Зараз: {value}.",
    "wizard.now": "Зараз: {value}",
    "wizard.title.prompt": "Назва задачі?",
    "wizard.title.hint": "Надішли повідомленням, до {max} символів.",
    "wizard.title.change": "Надішли нову назву або натисни «{keep}».",
    "wizard.description.prompt": "Опис?",
    "wizard.description.prompt_skip": "Опис? (або «{skip}»)",
    "wizard.description.hint": "Можна в кілька рядків.",
    "wizard.description.change": "Надішли новий, «{keep}» або «{clear}».",
    "wizard.assignees.prompt": "Хто виконавці?",
    "wizard.assignees.hint": "Натискай на людей, щоб обрати, потім «{next}».",
    "wizard.assignees.selected": "Обрано: {names}",
    "wizard.deadline.prompt": "Дедлайн?",
    "wizard.deadline.hint": (
        "Натисни кнопку або напиши дату з роком: 30.09.2026, 2026-09-30 або день тижня (пʼятниця)."
    ),
    "wizard.card.title": "Нова задача, перевір:",
    "wizard.card.board": "Дошка: {value}",
    "wizard.card.name": "Назва: {value}",
    "wizard.card.description": "Опис: {value}",
    "wizard.card.assignees": "Виконавці: {value}",
    "wizard.card.deadline": "Дедлайн: {value}",
    "wizard.nobody": "ніхто",
    "wizard.no_date": "немає",
    "wizard.resume": "У тебе є незавершена чернетка задачі{what}. Продовжити чи почати заново?",
    "wizard.cancelled": "Скасовано. Нічого не створено.",
    "wizard.nothing_to_cancel": "Скасовувати нічого: чернетки немає.",
    "wizard.expired": (
        "Чернетка задачі пролежала без руху 24 години, тож я її прибрав. /new почне знову."
    ),
    "wizard.draft_over": "Ця чернетка вже закрита. /new почне нову.",
    "wizard.stale": "Ця кнопка з попереднього кроку.",
    "wizard.use_buttons": "Натисни одну з кнопок.",
    "wizard.text_only": "Надішли відповідь текстом.",
    "wizard.empty_title": "Назва задачі не може бути порожньою. Надішли її текстом.",
    "wizard.too_long": "Назва задовга (довжина {length}, ліміт {limit}). Надішли коротшу.",
    "wizard.bad_date": (
        "Не розумію дату. Напиши її з роком: 30.09.2026 або 2026-09-30, або день тижня "
        "(пʼятниця), або натисни кнопку."
    ),
    "wizard.past": "Ця дата вже минула: {when}. Залишити?",
    "wizard.no_board": "Цієї дошки вже немає. Обери іншу.",
    "wizard.not_active_person": "Ця людина вже неактивна.",
    "wizard.create_failed": (
        "Не вдалося створити задачу: {why}. Натисни «{edit}», щоб виправити, або «{cancel}»."
    ),
    "wizard.create_error": "Зараз не вдалося створити задачу. Натисни «{create}» ще раз.",
    "wizard.created": "Створено #{id} {title}",
    "wizard.reason.unknown_assignee": "хтось із обраних людей уже неактивний",
    "wizard.reason.bad_board": "цієї дошки вже немає",
    "wizard.reason.title_required": "у задачі немає назви",
    "wizard.reason.title_too_long": "назва довша за {max} символів",
    "wizard.reason.other": "сервер відмовив ({code})",
    "button.cancel": "Скасувати",
    "button.keep": "Залишити",
    "button.clear": "Очистити",
    "button.skip": "Пропустити",
    "button.nobody": "Ніхто",
    "button.next": "Далі",
    "button.continue": "Продовжити",
    "button.start_over": "Почати заново",
    "button.today": "Сьогодні",
    "button.tomorrow": "Завтра",
    "button.in_3_days": "Через 3 дні",
    "button.next_week": "Через тиждень",
    "button.no_deadline": "Без дати",
    "button.change": "Змінити",
    "button.create": "Створити",
    "button.edit": "Редагувати",
    "weekday.0": "Пн",
    "weekday.1": "Вт",
    "weekday.2": "Ср",
    "weekday.3": "Чт",
    "weekday.4": "Пт",
    "weekday.5": "Сб",
    "weekday.6": "Нд",
    "status.Not Started": "Не розпочато",
    "status.Working on it": "В роботі",
    "status.Stuck": "Застрягло",
    "status.Done": "Закрито",
    "status.Repeating": "Повторюється",
    "notification.assigned_to_you": "Тебе призначили виконавцем: {ref}{by}",
    # TT-71: the site's history sentences (app/static/i18n/uk.js `event.*`, TT-69's
    # nominative forms), the task named in them.
    "notification.created_for": "{actor} створює задачу {ref} і призначає: {names}",
    "notification.created_self": "{actor} створює задачу {ref} і бере її собі",
    "notification.created_self_and": (
        "{actor} створює задачу {ref}, бере її собі і призначає: {names}"
    ),
    "notification.added": "{actor} призначає на задачу {ref}: {names}",
    "notification.joined": "{actor} долучається до задачі {ref}",
    "notification.removed": "{actor} знімає із задачі {ref}: {names}",
    "notification.left": "{actor} знімає себе із задачі {ref}",
    "notification.hand_over": "{actor} знімає себе і передає задачу {ref}: {names}",
    "notification.take_over": "{actor} забирає задачу {ref} собі; раніше на ній: {names}",
    "notification.reassigned": "{actor} передає задачу {ref}. Було: {removed}; тепер: {added}",
    "notification.deadline": "{actor} змінює дедлайн задачі {ref} на {date}",
    "notification.deadline_cleared": "{actor} прибирає дедлайн задачі {ref}",
    "notification.and": "і",
    "notification.status": "Статус {ref}: {old} -> {new}{by}",
    "notification.comment": "Новий коментар до {ref}{who}: {body}",
    "notification.created": "Нова задача {ref}{by}",
    "notification.updated": "Оновлено: {ref}",
    "notification.mentioned": "{name} згадує тебе в {ref}: {line}",
    "notification.by": " ({name})",
    "notification.from": " ({name})",
    "notification.file_added": "Новий файл до {ref}{who}: {names}",
    "notification.files_added": "Нові файли до {ref}{who}: {names}",
    "notification.comment_files": " (+{files})",
    "notification.files_one": "{n} файл",
    "notification.files_few": "{n} файли",
    "notification.files_many": "{n} файлів",
    "notification.digest_one": "{name} змінює {n} задачу{part}:",
    "notification.digest_few": "{name} змінює {n} задачі{part}:",
    "notification.digest_many": "{name} змінює {n} задач{part}:",
    # --- TT-20c: файли в боті (/attach, фото чи документ відповіддю) ---
    "menu.attach": "Прикріпити файл до задачі",
    "attach.usage": "Надішли /attach і номер задачі: /attach 12.",
    "attach.prompt": "Надішли фото або файл для {ref} відповіддю на це повідомлення.",
    "attach.placeholder": "Фото або файл для #{id}",
    "attach.not_found": "Задачі #{id} немає: її видалили або її ніколи не було.",
    "attach.no_target": (
        "До якої це задачі? Надішли відповіддю на сповіщення задачі або спершу надішли /attach 12."
    ),
    "attach.added": "Додано до {ref}",
    "attach.already": "Вже прикріплено до {ref}",
    "attach.too_large": (
        "Файл більший за 15 МБ. Не можу прийняти. Стисни його або додай до задачі посилання "
        "на нього."
    ),
    "attach.bump": "Наш сервер слабкий: точно хочеш надіслати файл понад 5 МБ?",
    "attach.bump_button": "Все одно прикріпити, {size} МБ",
    "attach.bad_type": (
        "Такий тип файлу не приймаємо. Приймаємо картинки (png, jpeg, gif, webp), pdf, zip, "
        "docx, xlsx, pptx, mp4, mov, heic, html, txt, csv і md."
    ),
    "attach.task_gone": "Задачі #{id} вже немає: нічого не збережено.",
    "attach.space_full": "Файлове місце команди заповнене: нічого не збережено. Скажи адміну.",
    "attach.lost": (
        "Цього файлу вже немає (минуло 10 хвилин або бот перезапустився). Надішли його ще раз."
    ),
    "attach.failed": "Файл не зберігся. Надішли його ще раз відповіддю на це повідомлення.",
    "wizard.card.photo": "+ 1 фото",
    "wizard.description.photo_hint": "Або надішли одне фото: його підпис стане описом.",
    "wizard.photo_only": (
        "Тут приймаємо текст або одне фото. Файл додаси до задачі, коли вона зʼявиться: "
        "відповіддю на її повідомлення."
    ),
    "wizard.photo_failed": (
        "Задачу #{id} створено, але фото не збереглося. Надішли його ще раз відповіддю "
        "на це повідомлення."
    ),
}
