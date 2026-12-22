"""The Russian texts: the same keys and placeholders as en.py."""

from __future__ import annotations

from typing import Final

from app.bot.i18n.glyphs import PIG

RU: Final[dict[str, str]] = {
    "language.question": "Выбери язык",
    "language.done": f"Готово: теперь говорю с тобой на {PIG}. /language сменит язык.",
    "menu.agents": "Подключить ИИ-помощника",
    "menu.language": "Сменить язык",
    "menu.login": "Получить ссылку для входа",
    "menu.name": "Сменить имя",
    "menu.new": "Создать задачу",
    "menu.notify_settings": "Настроить уведомления",
    "menu.tasks": "Задачи, назначенные мне",
    "menu.token": "Получить ключ для помощника",
    "start.greeting": (
        "Привет! Это {app}, трекер задач {team}. Паролей здесь нет: я "
        "узнаю тебя через Telegram.\nНажми «Поделиться номером» внизу чата. Я сверю твой "
        "номер телефона со списком команды. Если ты в списке, пущу сразу; если нет, спрошу "
        "админа трекера и напишу тебе здесь."
    ),
    "start.in": (
        "Привет, {name}! Ты в команде. Нажми кнопку ниже, а в браузере - «Войти». Пароль не "
        "нужен. Этот браузер запомнит тебя на {days} дней.\nКнопка действует {minutes} минут. "
        "Чтобы получить новую ссылку, отправь сюда /login. /tasks показывает твои задачи, "
        "/new создаёт новую."
    ),
    "start.admin": " Ты админ: тебе доступны /approve, /allow и /admins.",
    "start.open_tasks": "Тебя уже ждут открытые задачи: {count}. /tasks покажет их.",
    "access.pending": (
        "Админ трекера ({admins}) ещё не открыл тебе доступ. Тебе ничего делать не "
        "нужно: напишу здесь, как только это случится."
    ),
    "access.disabled": "Твой доступ отключён. Если это ошибка, напиши админу.",
    "access.unknown": "Сначала отправь /start: мне нужно знать, кто ты.",
    "access.not_admin": "Эта команда только для админов.",
    "access.not_active": "Твой доступ неактивен.",
    "access.approved": (
        "Тебе открыли доступ к {app}. Нажми кнопку ниже - я пришлю ссылку для"
        " входа. Пароль и почта не нужны: вход здесь через Telegram."
    ),
    "contact.not_own": "Поделись именно своим контактом: кнопка ниже.",
    "contact.bad_phone": (
        "Не могу прочитать этот номер. Попроси админа трекера добавить тебя вручную."
    ),
    "contact.conflict": (
        "Этот номер уже привязан к другому аккаунту. Напиши админу трекера - он разберётся."
    ),
    "contact.in": (
        "Ты в команде, {name}. Ссылка для входа - в следующем сообщении. Пароль не "
        "нужен: вход здесь через Telegram."
    ),
    "contact.thanks": (
        "Спасибо, {name}. Твоего номера пока нет в списке команды, поэтому я написал админу "
        "трекера ({admins}). Тебе ничего делать не нужно. Когда доступ откроют, я пришлю "
        "сюда кнопку «Получить ссылку для входа»."
    ),
    "admin.request": "{who} просит доступ; /approve {phone}",
    "admin.request_ms": "{who} просит доступ через Microsoft; /approve {email}",
    "button.get_link": "Получить ссылку для входа",
    "button.share_phone": "Поделиться номером",
    "button.open_tasks": "Открыть задачи в браузере",
    "button.open_task": "Открыть задачу",
    "button.open_task_n": "Открыть {id}: {title}",
    "login.hint": (
        "Эта ссылка и есть вход, пароль не нужен. Открой её и нажми «{button}» - браузер "
        "запомнит тебя на {days} дней.\nДействует {minutes} минут на всех устройствах. На "
        "компьютере открой ту же ссылку из чата. Никому не пересылай."
    ),
    "login.sign_in": "Вход: {url}",
    "page.continue": "Войти",
    "page.sign_in.title": "Вход",
    "page.sign_in.text": (
        "Нажми «{button}» - и этот браузер запомнит тебя на {days} дней. Пароль не нужен."
    ),
    "page.expired.title": "Ссылка не действует",
    "page.expired.text": (
        "Ссылки для входа живут недолго, и эта уже устарела - ничего не сломалось."
    ),
    "page.expired.press": (
        "Нажми кнопку ниже. Если новая ссылка не появится, отправь боту /login."
    ),
    "page.expired.button": "Получить новую ссылку в Telegram",
    "page.no_bot": "Telegram-бот команды ещё не подключён: напиши админу.",
    "page.not_approved.title": "Доступ ещё не одобрен",
    "page.not_approved.text": (
        "Админ трекера ещё не открыл тебе доступ. Сейчас ничего делать не нужно. Когда бот "
        "напишет в Telegram, нажми «Получить ссылку для входа»."
    ),
    "page.not_approved.button": "Открыть бота",
    "page.ms.back": "Назад ко входу",
    "page.ms.failed.title": "Вход не завершился",
    "page.ms.failed.text": (
        "Вход через Microsoft прервался или длился слишком долго. Начни заново со страницы входа."
    ),
    "page.ms.domain.title": "Это не аккаунт компании",
    "page.ms.domain.text": (
        "Домен этого аккаунта не принадлежит компании. Войди своим рабочим аккаунтом Microsoft."
    ),
    "page.ms.taken.title": "Подключён другой аккаунт Microsoft",
    "page.ms.taken.text": (
        "К твоему профилю уже подключён другой аккаунт Microsoft. Войди им или попроси "
        "админа его сменить."
    ),
    "page.ms.waiting.text": (
        "Админ трекера ещё не открыл тебе доступ. Сейчас ничего делать не нужно: когда "
        "откроет, войди через Microsoft ещё раз."
    ),
    "token.text": (
        "Твой ключ для ИИ-помощника и командной строки (API-токен). Для входа на сайт "
        "отправь /login, а не ключ. Показываю только один раз: сохрани его сейчас. Любой, у "
        "кого он есть, действует от твоего имени.\n"
        "\n"
        "<code>{token}</code>\n"
        "\n"
        "Две строки для CLI, готовы к вставке:\n"
        "<pre>TASKS_URL={url}\n"
        "TASKS_TOKEN={token}</pre>\n"
        "Метка: {label}. Если потеряешь, отправь /token ещё раз и получишь новый."
    ),
    "tasks.empty": "Сейчас на тебе нет открытых задач. Наслаждайся тишиной.",
    "tasks.header_one": "Твои открытые задачи на доске {board} ({total}):",
    "tasks.header": "Твои открытые задачи ({total}):",
    "tasks.more": "...и ещё {count} на сайте: {url}/",
    "tasks.from": "от {name}",
    "tasks.asked_header": "Твои поручения ({total}):",
    "tasks.asked_more": "...и ещё {count}: {url}",
    "tasks.nobody": "Без исполнителя",
    "whoami.id": "Telegram id: {id}",
    "whoami.unknown": "Тебя ещё нет в системе: отправь /start.",
    "whoami.name": "Имя: {name}",
    "whoami.state": "Доступ: {state}",
    "whoami.role": "Роль: {role}",
    "whoami.notify": "Уведомления: {mode}",
    "whoami.lang": "Язык: {lang}",
    "whoami.outlets": "Куда: {outlets}",
    "state.pending": "ждёт одобрения",
    "state.active": "открыт",
    "state.disabled": "отключён",
    "role.admin": "админ",
    "role.member": "участник",
    "lang.en": "английский",
    "lang.uk": "украинский",
    "lang.ru": PIG,
    "agents.caption": (
        "Твой набор для агента, внутри твой ключ к трекеру и MCP.\n"
        "1. Распакуй куда угодно.\n"
        "2. Дай папку своему агенту Claude и скажи: используй этот набор. "
        "Настраивать ничего не нужно.\n"
        "Никому его не пересылай: кто им владеет, действует от твоего имени. "
        "Если он попал к кому-то ещё, скажи админу."
    ),
    "agents.missing": "Набора для агента на этом сервере нет. Скажи админу, пожалуйста.",
    "notify.label.mine": "Мои и созданные мной",
    "notify.label.all": "Все задачи",
    "notify.label.off": "Выключены",
    "notify.text": (
        "Уведомления: {current}.\n"
        "{mine} - задачи, где ты среди исполнителей или автор.\n"
        "{all} - каждая новая задача, назначение, смена статуса и комментарий на всех досках.\n"
        "{off} - бот ничего не присылает."
    ),
    "notify.usage": (
        "Выбери режим кнопкой или командой: /notify_settings mine, "
        "/notify_settings all или /notify_settings off."
    ),
    "notify.answer": "Уведомления: {label}",
    "notify.outlet.telegram": "Telegram",
    "notify.outlet.teams": "Teams",
    "notify.outlet.both": "Telegram и Teams",
    "notify.where": "Куда приходят: {current}.",
    "notify.where_answer": "Уведомления приходят в: {label}",
    "notify.where_gone": "Teams не подключён: уведомления приходят в Telegram.",
    "name.current": (
        "Твоё имя в трекере: {name}.\n"
        "Чтобы сменить, отправь /name и новое имя: от 2 до 40 символов в одной строке, "
        "хотя бы одна буква."
    ),
    "name.done": "Готово: теперь команда видит тебя как {name}.",
    "name.bad": "Имя должно быть от 2 до 40 символов в одной строке, хотя бы с одной буквой.",
    "help.public": (
        "Команды: /agents /attach /language /login /name /new /notify_settings /tasks /token\n"
        "Я понимаю только команды. Отправь /login, чтобы получить ссылку для входа без "
        "пароля. /tasks показывает твои задачи, /new создаёт новую. Остальные команды с "
        "описаниями есть в меню «/».\n"
        "«Мои задачи» в боте и на сайте - это задачи, назначенные тебе; уведомления в режиме "
        "«Мои и созданные мной» приходят и по задачам, где ты автор."
    ),
    "help.admin": " | для админов: /approve /allow /admins",
    "approve.usage": (
        "Формат: /approve +380501234567, /approve @username, /approve <telegram id> или "
        "/approve name@company.com (вход через Microsoft)"
    ),
    "allow.usage": "Формат: /allow +380501234567 или /allow @username",
    "approve.added": (
        "Добавил {entry} в список доступа. Этот человек мне ещё не писал; пущу, как только напишет."
    ),
    "approve.no_user": "Человек с Telegram id {id} мне ещё не писал.",
    "approve.already": "{name} уже в команде.",
    "approve.done": "{name} теперь в команде, я сообщил.",
    "approve.done_ms": "{name} теперь в команде, входит через Microsoft.",
    "approve.no_email": "Ещё никто не входил через Microsoft как {email}.",
    "allow.added": "Добавил {entry} в список доступа.",
    "allow.already": "{entry} уже есть в списке доступа.",
    "allow.waiting": (
        " {name} ждёт подтверждения. Отправь /approve {entry}, чтобы сразу открыть доступ. Я "
        "напишу об этом в чате."
    ),
    "admins.header": "Админы:",
    "admins.env_id": "- tg {id} (ADMIN_TELEGRAM_IDS; ещё не писал мне)",
    "admins.env_name": "- @{name} (ADMIN_USERNAMES; ещё не писал мне)",
    "wizard.board.prompt": "Какая доска?",
    "wizard.now_board": "Сейчас: {value}.",
    "wizard.now": "Сейчас: {value}",
    "wizard.title.prompt": "Название задачи?",
    "wizard.title.hint": "Отправь сообщением, до {max} символов.",
    "wizard.title.change": "Отправь новое название или нажми «{keep}».",
    "wizard.description.prompt": "Описание?",
    "wizard.description.prompt_skip": "Описание? (или «{skip}»)",
    "wizard.description.hint": "Можно в несколько строк.",
    "wizard.description.change": "Отправь новое, «{keep}» или «{clear}».",
    "wizard.assignees.prompt": "Кто исполнители?",
    "wizard.assignees.hint": "Нажимай на людей, чтобы выбрать, потом «{next}».",
    "wizard.assignees.selected": "Выбрано: {names}",
    "wizard.deadline.prompt": "Дедлайн?",
    "wizard.deadline.hint": (
        "Нажми кнопку или напиши дату с годом: 30.09.2026, 2026-09-30 или день недели (пятница)."
    ),
    "wizard.card.title": "Новая задача, проверь:",
    "wizard.card.board": "Доска: {value}",
    "wizard.card.name": "Название: {value}",
    "wizard.card.description": "Описание: {value}",
    "wizard.card.assignees": "Исполнители: {value}",
    "wizard.card.deadline": "Дедлайн: {value}",
    "wizard.nobody": "никто",
    "wizard.no_date": "нет",
    "wizard.resume": (
        "У тебя есть незаконченный черновик задачи{what}. Продолжить или начать заново?"
    ),
    "wizard.cancelled": "Отменено. Ничего не создано.",
    "wizard.nothing_to_cancel": "Отменять нечего: черновика нет.",
    "wizard.expired": (
        "Черновик задачи пролежал без движения 24 часа, так что я его убрал. /new начнёт заново."
    ),
    "wizard.draft_over": "Этот черновик уже закрыт. /new начнёт новый.",
    "wizard.stale": "Эта кнопка с предыдущего шага.",
    "wizard.use_buttons": "Нажми одну из кнопок.",
    "wizard.text_only": "Отправь ответ текстом.",
    "wizard.empty_title": "Название задачи не может быть пустым. Отправь его текстом.",
    "wizard.too_long": (
        "Название слишком длинное (длина {length}, лимит {limit}). Отправь покороче."
    ),
    "wizard.bad_date": (
        "Не понимаю дату. Напиши её с годом: 30.09.2026 или 2026-09-30, или день недели "
        "(пятница), или нажми кнопку."
    ),
    "wizard.past": "Эта дата уже прошла: {when}. Оставить?",
    "wizard.no_board": "Этой доски уже нет. Выбери другую.",
    "wizard.not_active_person": "Этот человек уже неактивен.",
    "wizard.create_failed": (
        "Не получилось создать задачу: {why}. Нажми «{edit}», чтобы поправить, или «{cancel}»."
    ),
    "wizard.create_error": "Сейчас не получилось создать задачу. Нажми «{create}» ещё раз.",
    "wizard.created": "Создано #{id} {title}",
    "wizard.reason.unknown_assignee": "кто-то из выбранных людей уже неактивен",
    "wizard.reason.bad_board": "этой доски уже нет",
    "wizard.reason.title_required": "у задачи нет названия",
    "wizard.reason.title_too_long": "название длиннее {max} символов",
    "wizard.reason.other": "сервер отказал ({code})",
    "button.cancel": "Отмена",
    "button.keep": "Оставить",
    "button.clear": "Очистить",
    "button.skip": "Пропустить",
    "button.nobody": "Никто",
    "button.next": "Дальше",
    "button.continue": "Продолжить",
    "button.start_over": "Начать заново",
    "button.today": "Сегодня",
    "button.tomorrow": "Завтра",
    "button.in_3_days": "Через 3 дня",
    "button.next_week": "Через неделю",
    "button.no_deadline": "Без даты",
    "button.change": "Изменить",
    "button.create": "Создать",
    "button.edit": "Редактировать",
    "weekday.0": "Пн",
    "weekday.1": "Вт",
    "weekday.2": "Ср",
    "weekday.3": "Чт",
    "weekday.4": "Пт",
    "weekday.5": "Сб",
    "weekday.6": "Вс",
    "status.Not Started": "Не начато",
    "status.Working on it": "В работе",
    "status.Stuck": "Застряло",
    "status.Done": "Закрыто",
    "status.Repeating": "Повторяется",
    "notification.assigned_to_you": "Тебя назначили исполнителем: {ref}{by}",
    # TT-71: the site's history sentences (app/static/i18n/ru.js `event.*`, TT-69's
    # nominative forms), the task named in them.
    "notification.created_for": "{actor} создаёт задачу {ref} и назначает: {names}",
    "notification.created_self": "{actor} создаёт задачу {ref} и берёт её себе",
    "notification.created_self_and": (
        "{actor} создаёт задачу {ref}, берёт её себе и назначает: {names}"
    ),
    "notification.added": "{actor} назначает на задачу {ref}: {names}",
    "notification.joined": "{actor} присоединяется к задаче {ref}",
    "notification.removed": "{actor} снимает с задачи {ref}: {names}",
    "notification.left": "{actor} снимает себя с задачи {ref}",
    "notification.hand_over": "{actor} снимает себя и передаёт задачу {ref}: {names}",
    "notification.take_over": "{actor} забирает задачу {ref} себе; раньше на ней: {names}",
    "notification.reassigned": "{actor} передаёт задачу {ref}. Было: {removed}; теперь: {added}",
    "notification.deadline": "{actor} меняет дедлайн задачи {ref} на {date}",
    "notification.deadline_cleared": "{actor} убирает дедлайн задачи {ref}",
    "notification.and": "и",
    "notification.status": "Статус {ref}: {old} -> {new}{by}",
    "notification.comment": "Новый комментарий к {ref}{who}: {body}",
    "notification.created": "Новая задача {ref}{by}",
    "notification.updated": "Обновлено: {ref}",
    "notification.mentioned": "{name} упоминает тебя в {ref}: {line}",
    "notification.by": " ({name})",
    "notification.from": " ({name})",
    "notification.file_added": "Новый файл к {ref}{who}: {names}",
    "notification.files_added": "Новые файлы к {ref}{who}: {names}",
    "notification.comment_files": " (+{files})",
    "notification.files_one": "{n} файл",
    "notification.files_few": "{n} файла",
    "notification.files_many": "{n} файлов",
    "notification.digest_one": "{name} меняет {n} задачу{part}:",
    "notification.digest_few": "{name} меняет {n} задачи{part}:",
    "notification.digest_many": "{name} меняет {n} задач{part}:",
    # --- TT-20c: файлы в боте (/attach, фото или документ ответом) ---
    "menu.attach": "Прикрепить файл к задаче",
    "attach.usage": "Отправь /attach и номер задачи: /attach 12.",
    "attach.prompt": "Отправь фото или файл для {ref} ответом на это сообщение.",
    "attach.placeholder": "Фото или файл для #{id}",
    "attach.not_found": "Задачи #{id} нет: её удалили или её никогда не было.",
    "attach.no_target": (
        "К какой это задаче? Отправь ответом на уведомление задачи или сначала отправь /attach 12."
    ),
    "attach.added": "Добавлено к {ref}",
    "attach.already": "Уже прикреплено к {ref}",
    "attach.too_large": (
        "Файл больше 15 МБ. Я не могу его принять. Сожми его или добавь в задачу ссылку на него."
    ),
    "attach.bump": "Наш сервер слабый: точно хочешь отправить файл больше 5 МБ?",
    "attach.bump_button": "Всё равно прикрепить, {size} МБ",
    "attach.bad_type": (
        "Такой тип файла не принимаем. Принимаем картинки (png, jpeg, gif, webp), pdf, zip, "
        "docx, xlsx, pptx, mp4, mov, heic, html, txt, csv и md."
    ),
    "attach.task_gone": "Задачи #{id} уже нет: ничего не сохранено.",
    "attach.space_full": "Файловое место команды заполнено: ничего не сохранено. Скажи админу.",
    "attach.lost": (
        "Этого файла уже нет (прошло 10 минут или бот перезапустился). Отправь его ещё раз."
    ),
    "attach.failed": "Файл не сохранился. Отправь его ещё раз ответом на это сообщение.",
    "wizard.card.photo": "+ 1 фото",
    "wizard.description.photo_hint": "Или отправь одно фото: его подпись станет описанием.",
    "wizard.photo_only": (
        "Здесь принимаем текст или одно фото. Файл добавишь к задаче, когда она появится: "
        "ответом на её сообщение."
    ),
    "wizard.photo_failed": (
        "Задача #{id} создана, но фото не сохранилось. "
        "Отправь его ещё раз ответом на это сообщение."
    ),
}
