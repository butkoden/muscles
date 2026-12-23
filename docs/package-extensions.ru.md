# Расширения пакетов

Расширения позволяют одному пакету предложить свою возможность другому пакету, даже если получатель будет установлен позже.

Например, `records` умеет загружать записи и проверять права на них. `storage` нужно узнать, можно ли показать файл, прикреплённый к записи. Чтобы `storage` не импортировал `records`, пакет `records` объявляет обработчик через общее расширение. Его получает `muscles-permissions`, а `storage` обращается к реестру permissions.

## Из чего состоит механизм

1. **Пакет-отправитель** возвращает `PackageExtension(target, value)` из метода `extensions()`.
2. **Muscles** сохраняет значение в реестре приложения под ключом `target`.
3. **Пакет-получатель** подписывается на этот ключ и получает все соответствующие значения.

Предпочтительно использовать объявленный получателем `PackagePort`: он фиксирует идентификатор, версию, кратность (`single` или `many`), владельца контракта и допустимые роли вкладов. Строковый `target` пока поддерживается для совместимости; Muscles трактует его как legacy-ключ без проверки контракта.

## Пример

Здесь пакет `producer` передаёт строку, а пакет `consumer` собирает строки в собственный реестр. В реальном приложении вместо строки может передаваться объект обработчика.

```python
from muscles.core import (
    MusclesPackage,
    PackageExtension,
    PackagePort,
    PackagePortKind,
    PackageService,
    get_application_registry,
    install_package,
)

HANDLERS_PORT = PackagePort(
    "example.handlers", version=1, cardinality="many",
    owner="consumer", kinds={PackagePortKind.HANDLER, PackagePortKind.DATA_PROVIDER},
)


class HandlerRegistry:
    def __init__(self):
        self.handlers = []

    def register(self, handler):
        self.handlers.append(handler)


class ProducerPackage(MusclesPackage):
    namespace = "producer"

    def extensions(self, app, runtime):
        return [PackageExtension(
            target=HANDLERS_PORT,
            value="обработчик",
            kind=PackagePortKind.HANDLER,
            owner="consumer",
        )]


class ConsumerPackage(MusclesPackage):
    namespace = "consumer"

    def services(self, app, runtime):
        handlers = HandlerRegistry()
        extensions = get_application_registry(app)
        extensions.subscribe_extensions(HANDLERS_PORT, handlers.register)
        return [PackageService(HandlerRegistry, handlers)]


# app — заранее созданное приложение Muscles.
install_package(app, {}, ProducerPackage())
install_package(app, {}, ConsumerPackage())

handlers = app.container.resolve(HandlerRegistry)
assert handlers.handlers == ["обработчик"]
```

### Если отправитель установлен первым

1. `producer` объявляет расширение.
2. Muscles сохраняет его: подписчика пока нет.
3. `consumer` подписывается на `example.handlers`.
4. Muscles сразу передаёт ему сохранённое значение.

### Если получатель установлен первым

1. `consumer` подписывается на `example.handlers`.
2. `producer` объявляет расширение.
3. Muscles сразу передаёт значение подписчику.

Таким образом, результат не зависит от порядка установки этих пакетов. Доставка выполняется **синхронно** и в порядке регистрации значений.

## Роли вкладов и адресация по владельцу

`PackagePortKind` различает роль вклада: `UI`, `HANDLER`, `DATA_PROVIDER`,
`POLICY` или `CAPABILITY`. Порт объявляет допустимый набор ролей; каждый
типизированный `PackageExtension` обязан указать одну роль из этого набора.
Это проверка совместимости метаданных контракта, а не автоматическое
распознавание структуры или безопасность обработчика.

Одинаковый `id` означает общий логический порт. Повторное объявление ID с
другой версией, кратностью или набором ролей считается конфликтом. Поле
`PackagePort.owner` называет пакет-владельца контракта. У нескольких
совместимых объявлений одного ID могут быть разные владельцы.

Вклад без владельца-получателя рассылается всем подписчикам этого ID. Чтобы
доставить его только подписчикам конкретного пакета, укажите `owner` в
`PackageExtension`. Подписчик задаёт свой пакет через `PackagePort.owner`.
Например, для общего порта блоков можно объявить один и тот же ID и роли у
нескольких потребителей; вклад с `owner="sites"` получит только Sites.

```python
PackageExtension(
    target=SITE_BLOCK_PORT,
    value=MY_SITE_BLOCK,
    kind=PackagePortKind.UI,
    owner="sites",
)
```

## Если получатель отсутствует

Расширение остаётся в памяти и будет передано, если получатель подключится позже. Проверить расширения без подписчиков можно так:

```python
from muscles.core import doctor_application, get_application_registry

pending = get_application_registry(app).unhandled_extensions()
print(pending)  # Например: {"example.handlers": 1}

report = doctor_application(app)
print(report.get("unhandled_extensions", {}))
```

При наличии таких расширений диагностика возвращает `warning`, если другая проверка не обнаружила ошибку. Решение о том, считать ли отсутствие получателя ошибкой запуска, принимает приложение.

## Что нужно учитывать

- `extensions()` — необязательный hook; если его нет, пакет ничего не объявляет. Он может принимать нужные аргументы из `app`, `runtime`, `config`.
- Для нового контракта получатель объявляет `PackagePort`, задаёт владельца, допустимые роли, версию и кратность. Несколько вкладов принимаются только портом `many`.
- Проверку типа значения, повторной регистрации и бизнес-правил выполняет получатель.
- Подписчик вызывается сразу. Если он вызовет исключение, оно передаётся вызывающему коду; автоматического повтора и отката действий других подписчиков нет.
- Обязательные порты можно отметить `required=True`; наличие провайдера проверяется после установки пакетов. Транзакционность вызовов подписчика не гарантируется.
- Реестр принадлежит конкретному приложению и хранит значения в памяти. Передавайте через него объявления; соединения с БД и другие рабочие ресурсы размещайте в контейнере сервисов.

Пример для разрешений и вложений приведён в документации `muscles-permissions`.
