from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from muscles.core import (
    ActionDispatcher,
    Configurator,
    DependencyContainer,
    GenerationRequest,
    MusclesPackage,
    NoopTelemetry,
    PackageService,
    TelemetryProvider,
    doctor_application,
    get_application_registry,
    inspect_application,
    install_package,
    resolve_telemetry,
)


class DemoRuntime:
    def __init__(self, endpoint: str):
        self.endpoint = endpoint


class DemoGenerator:
    name = "demo"

    def supports(self, generator_type: str) -> bool:
        return generator_type == "demo"

    def generate(self, project_root: Path, request: GenerationRequest) -> list[str]:
        return [str(project_root / f"{request.name}.demo")]


class DemoPackage(MusclesPackage):
    namespace = "demo"

    def build_runtime(self, app, config) -> Any:
        return DemoRuntime(endpoint=config["endpoint"])

    def services(self, app, runtime, config) -> Any:
        return [PackageService(DemoRuntime, runtime)]

    def actions(self, app, runtime, config) -> Any:
        return [
            {
                "name": "demo.echo",
                "description": "Echo through demo runtime",
                "input_schema": {
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                },
                "transports": ["cli", "mcp"],
                "handler": self.echo,
            }
        ]

    def echo(self, payload, context):
        runtime = context.application.container.resolve(DemoRuntime)
        return {"text": payload["text"], "endpoint": runtime.endpoint, "transport": context.transport}

    def inspection_provider(self, app, runtime, config) -> Any:
        return lambda: {
            "features": ["echo"],
            "config_keys": sorted(config.keys()),
            "api_token": "must-not-leak",
        }

    def doctor_provider(self, app, runtime, config) -> Any:
        return lambda: {
            "status": "ok",
            "checks": [{"name": "demo.endpoint", "status": "ok"}],
            "password": "must-not-leak",
        }

    def generator_providers(self, app, runtime, config) -> Any:
        return [DemoGenerator()]


class RecordingTelemetry(TelemetryProvider):
    def __init__(self):
        self.spans: list[tuple[str, dict]] = []

    @contextmanager
    def span(self, name: str, **attributes) -> Any:
        self.spans.append((name, dict(attributes)))
        yield


class DemoApp:
    container: DependencyContainer
    config = Configurator(
        obj={
            "main": {"ENV": "development"},
            "packages": {
                "demo": {
                    "endpoint": "https://demo.local",
                    "api_token": "secret-value",
                }
            }
        }
    )


class KeywordConfigPackage(MusclesPackage):
    namespace = "keyword"

    def build_runtime(self, app, config) -> Any:
        return DemoRuntime(endpoint=config["endpoint"])

    def services(self, app, runtime) -> Any:
        return {DemoRuntime: runtime}

    def actions(self, app, runtime, *, config) -> Any:
        return []


class PartialPackage:
    namespace = "partial"

    def build_runtime(self, app, config) -> Any:
        return DemoRuntime(endpoint=config["endpoint"])

    def services(self, runtime) -> Any:
        return [PackageService(DemoRuntime, runtime)]


class NoRuntimePackage:
    namespace = "no_runtime"

    def services(self, app, runtime, config) -> Any:
        del app, config
        return {DemoRuntime: DemoRuntime(endpoint="no-runtime")}


class MissingNamespacePackage:
    def build_runtime(self, app, config) -> Any:
        return DemoRuntime(endpoint="missing")


def test_install_package_registers_runtime_services_actions_inspection_doctor_and_generators():
    app = DemoApp()

    runtime = install_package(app, None, DemoPackage())

    assert isinstance(runtime, DemoRuntime)
    assert app.container.resolve(DemoRuntime) is runtime

    result = ActionDispatcher(app).execute("demo.echo", {"text": "hello"}, transport="cli")
    assert result.value == {
        "text": "hello",
        "endpoint": "https://demo.local",
        "transport": "cli",
    }

    registry = get_application_registry(app)
    assert registry.packages["demo"]["namespace"] == "demo"
    assert "runtime" not in registry.packages["demo"]
    assert registry.generator_registry.resolve("demo").generate(Path("/tmp"), GenerationRequest("demo", "sample")) == [
        "/tmp/sample.demo"
    ]

    contract = inspect_application(app)
    assert contract["packages"] == [{"namespace": "demo", "name": "DemoPackage"}]
    assert contract["capabilities"]["demo"]["features"] == ["echo"]
    assert contract["capabilities"]["demo"]["config_keys"] == ["api_token", "endpoint"]
    assert contract["capabilities"]["demo"]["api_token"] == "<redacted>"

    doctor = doctor_application(app)
    assert doctor["status"] == "ok"
    assert doctor["packages"]["demo"]["checks"] == [{"name": "demo.endpoint", "status": "ok"}]
    assert doctor["packages"]["demo"]["password"] == "<redacted>"


def test_install_package_uses_neutral_telemetry_provider_without_leaking_config_values():
    app = DemoApp()
    telemetry = RecordingTelemetry()
    app.container = DependencyContainer()
    app.container.register(TelemetryProvider, telemetry)

    install_package(app, None, DemoPackage())
    doctor_application(app)

    span_names = [name for name, _attrs in telemetry.spans]
    assert span_names == [
        "muscles.package.install",
        "muscles.package.runtime.build",
        "muscles.package.services.register",
        "muscles.package.actions.register",
        "muscles.package.inspect.register",
        "muscles.package.doctor.register",
        "muscles.package.generators.register",
        "muscles.package.doctor.run",
    ]
    assert all(attrs["muscles.package.namespace"] == "demo" for _name, attrs in telemetry.spans)
    assert all("secret-value" not in str(attrs) for _name, attrs in telemetry.spans)


def test_resolve_telemetry_defaults_to_noop_provider():
    assert isinstance(resolve_telemetry(object()), NoopTelemetry)


def test_install_package_supports_keyword_only_config_hooks():
    app = DemoApp()
    runtime = install_package(app, {"endpoint": "keyword"}, KeywordConfigPackage())

    assert app.container.resolve(DemoRuntime) is runtime


def test_install_package_registers_generic_extensions():
    from muscles.core import PackageExtension
    handler = object()

    class PermissionResourcePackage(MusclesPackage):
        namespace = "notes"

        def extensions(self):
            return [PackageExtension("example.resources", handler)]

    app = DemoApp()
    install_package(app, {}, PermissionResourcePackage())

    registry = get_application_registry(app)
    assert registry.unhandled_extensions() == {"example.resources": 1}
    assert doctor_application(app)["unhandled_extensions"] == {"example.resources": 1}
    received = []
    registry.subscribe_extensions("example.resources", received.append)
    assert received == [handler]
    assert registry.unhandled_extensions() == {}
    registry.add_extension(PackageExtension("example.resources", "later"))
    assert received == [handler, "later"]


def test_typed_package_ports_validate_required_and_cardinality():
    from muscles.core import ApplicationRegistry, PackageExtension, PackagePort

    registry = ApplicationRegistry()
    port = PackagePort("example.renderer.v1", version=1, cardinality="single")
    received = []
    registry.subscribe_extensions(port, received.append, required=True)
    registry.add_extension(PackageExtension(port, "renderer"))
    assert received == ["renderer"]
    registry.validate_ports()
    assert registry.extension_values(port) == ("renderer",)

    try:
        registry.add_extension(PackageExtension(port, "duplicate"))
    except ValueError as exc:
        assert "only one provider" in str(exc)
    else:
        raise AssertionError("single provider port accepted a second contribution")


def test_typed_package_port_is_order_independent_and_required_is_checked_at_bootstrap():
    from muscles.core import ApplicationRegistry, PackageExtension, PackagePort

    port = PackagePort("example.documents.v1", cardinality="many")
    registry = ApplicationRegistry()
    registry.add_extension(PackageExtension(port, "provider-first"))
    received = []
    registry.subscribe_extensions(port, received.append, required=True)
    registry.add_extension(PackageExtension(port, "provider-later"))
    assert received == ["provider-first", "provider-later"]
    registry.validate_ports()

    missing = ApplicationRegistry()
    missing.subscribe_extensions(port, lambda _: None, required=True)
    try:
        missing.validate_ports()
    except ValueError as exc:
        assert "example.documents.v1" in str(exc)
    else:
        raise AssertionError("required port without a provider passed validation")


def test_install_package_accepts_partial_package_without_optional_hooks():
    app = DemoApp()

    runtime = install_package(app, {"endpoint": "partial"}, PartialPackage())

    assert app.container.resolve(DemoRuntime) is runtime
    contract = inspect_application(app)
    assert contract["packages"] == [{"namespace": "partial", "name": "PartialPackage"}]
    assert contract["capabilities"] == {}
    assert doctor_application(app) == {"status": "ok", "packages": {}}


def test_package_ports_merge_compatible_owners_and_route_extensions_by_owner_and_kind():
    from muscles.core import ApplicationRegistry, PackageExtension, PackagePort, PackagePortKind

    sites_port = PackagePort(
        "content.extensions", owner="sites", kinds={PackagePortKind.UI, PackagePortKind.HANDLER}
    )
    creator_port = PackagePort(
        "content.extensions", owner="creator", kinds={PackagePortKind.UI, PackagePortKind.HANDLER}
    )
    registry = ApplicationRegistry()
    sites_values, creator_values = [], []
    registry.add_extension(PackageExtension(sites_port, "shared-ui", kind=PackagePortKind.UI))
    registry.subscribe_extensions(sites_port, sites_values.append)
    registry.subscribe_extensions(creator_port, creator_values.append)

    registry.add_extension(PackageExtension(sites_port, "creator-handler", kind="handler", owner="creator"))

    assert sites_values == ["shared-ui"]
    assert creator_values == ["shared-ui", "creator-handler"]
    assert registry.extension_values(sites_port) == ("shared-ui",)
    assert registry.extension_values(creator_port) == ("shared-ui", "creator-handler")


def test_package_port_rejects_incompatible_same_id_or_unsupported_extension_kind():
    from muscles.core import ApplicationRegistry, PackageExtension, PackagePort, PackagePortKind

    registry = ApplicationRegistry()
    ui_port = PackagePort("content.extensions", owner="sites", kinds={PackagePortKind.UI})
    registry.subscribe_extensions(ui_port, lambda _: None)

    try:
        registry.subscribe_extensions(
            PackagePort("content.extensions", owner="creator", kinds={PackagePortKind.CAPABILITY}),
            lambda _: None,
        )
    except ValueError as exc:
        assert "Conflicting package port contract" in str(exc)
    else:
        raise AssertionError("same port id accepted incompatible contribution kinds")

    try:
        registry.add_extension(PackageExtension(ui_port, "wrong-kind", kind=PackagePortKind.POLICY))
    except ValueError as exc:
        assert "does not accept kind" in str(exc)
    else:
        raise AssertionError("port accepted an unsupported contribution kind")


def test_package_port_requires_kind_for_typed_extension_and_owner_for_scoped_delivery():
    from muscles.core import ApplicationRegistry, PackageExtension, PackagePort, PackagePortKind

    port = PackagePort("content.extensions", owner="sites", kinds={PackagePortKind.UI})
    registry = ApplicationRegistry()
    received = []
    registry.subscribe_extensions(port, received.append)

    try:
        registry.add_extension(PackageExtension(port, "untyped"))
    except ValueError as exc:
        assert "requires an extension kind" in str(exc)
    else:
        raise AssertionError("typed port accepted an untyped extension")

    try:
        PackagePort("content.extensions", owner="", kinds={PackagePortKind.UI})
    except ValueError as exc:
        assert "owner" in str(exc)
    else:
        raise AssertionError("port accepted an empty owner")


def test_install_package_accepts_package_without_runtime_hook():
    app = DemoApp()

    runtime = install_package(app, {}, NoRuntimePackage())

    assert runtime is None
    assert app.container.resolve(DemoRuntime).endpoint == "no-runtime"
    assert inspect_application(app)["packages"] == [{"namespace": "no_runtime", "name": "NoRuntimePackage"}]


def test_install_package_requires_non_empty_namespace():
    app = DemoApp()

    try:
        install_package(app, {}, MissingNamespacePackage())
    except ValueError as exc:
        assert str(exc) == "Muscles package must define a non-empty namespace"
    else:
        raise AssertionError("install_package must reject packages without namespace")
