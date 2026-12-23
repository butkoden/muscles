from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .generator import GeneratorRegistry
from .ports import PackagePort, PackagePortKind


@dataclass(frozen=True)
class _ExtensionValue:
    value: Any
    kind: PackagePortKind | None
    owner: str | None


@dataclass(frozen=True)
class _ExtensionSubscriber:
    callback: Any
    owner: str | None


@dataclass
class ApplicationRegistry:
    routes: list[Any] = field(default_factory=list)
    schemas: list[Any] = field(default_factory=list)
    rules: list[Any] = field(default_factory=list)
    permissions: dict[str, Any] = field(default_factory=dict)
    permission_policy_extensions: dict[str, dict[str, Any]] = field(default_factory=dict)
    extensions: dict[str, list[Any]] = field(default_factory=dict)
    extension_subscribers: dict[str, list[Any]] = field(default_factory=dict, repr=False)
    port_contracts: dict[str, PackagePort] = field(default_factory=dict, repr=False)
    required_ports: set[tuple[str, str | None]] = field(default_factory=set, repr=False)
    events: dict[str, list[Any]] = field(default_factory=dict)
    cli: list[Any] = field(default_factory=list)
    actions: list[Any] = field(default_factory=list)
    sql: list[Any] = field(default_factory=list)
    packages: dict[str, dict[str, Any]] = field(default_factory=dict)
    inspection_providers: dict[str, Any] = field(default_factory=dict)
    doctor_providers: dict[str, Any] = field(default_factory=dict)
    generator_registry: GeneratorRegistry = field(default_factory=GeneratorRegistry)
    openapi: dict[str, Any] = field(default_factory=dict)
    _actions_by_name: dict[str, Any] = field(default_factory=dict)

    def add_route(self, route: Any) -> None:
        self.routes.append(route)

    def add_schema(self, schema: Any) -> None:
        self.schemas.append(schema)

    def add_rule(self, rule: Any) -> None:
        self.rules.append(rule)

    def add_permission(self, permission: Any) -> None:
        permission_id = getattr(permission, "id", None)
        if not isinstance(permission_id, str) or not permission_id:
            raise ValueError("Permission must have an id")
        if permission_id in self.permissions:
            raise ValueError(f"Duplicate permission: {permission_id}")
        existing = getattr(permission, "policies", {})
        collisions = set(existing) & set(self.permission_policy_extensions.get(permission_id, {}))
        if collisions:
            raise ValueError(f"Duplicate permission policies for {permission_id}: {sorted(collisions)}")
        self.permissions[permission_id] = permission

    def add_permission_policy(self, extension: Any) -> None:
        permission_id = getattr(extension, "permission_id", None)
        policy_id = getattr(extension, "policy_id", None)
        policy = getattr(extension, "policy", None)
        if (not isinstance(permission_id, str) or not permission_id
                or not isinstance(policy_id, str) or not policy_id
                or not callable(getattr(policy, "handler", None))):
            raise ValueError("Invalid permission policy extension")
        existing = self.permission_policy_extensions.get(permission_id, {})
        base = self.permissions.get(permission_id)
        if policy_id in existing or (base is not None and policy_id in getattr(base, "policies", {})):
            raise ValueError(f"Duplicate permission policy: {permission_id}:{policy_id}")
        self.permission_policy_extensions.setdefault(permission_id, {})[policy_id] = policy

    def validate_permission_extensions(self) -> None:
        missing = set(self.permission_policy_extensions) - set(self.permissions)
        if missing:
            raise ValueError(f"Unknown permissions for policy extensions: {sorted(missing)}")

    def _extension_target(self, target: str | PackagePort) -> str:
        if isinstance(target, PackagePort):
            existing = self.port_contracts.get(target.id)
            if existing is not None and (
                existing.version != target.version
                or existing.cardinality != target.cardinality
                or existing.kinds != target.kinds
            ):
                raise ValueError(f"Conflicting package port contract: {target.id}")
            if existing is None:
                self.port_contracts[target.id] = target
            return target.id
        if not isinstance(target, str) or not target:
            raise ValueError("Package extension must declare a target")
        return target

    def add_extension(self, extension: Any) -> None:
        raw_target = getattr(extension, "target", None)
        typed_target = isinstance(raw_target, PackagePort)
        target = self._extension_target(raw_target)
        contract = self.port_contracts.get(target)
        kind = getattr(extension, "kind", None)
        if kind is not None:
            try:
                kind = PackagePortKind(kind)
            except ValueError as exc:
                raise ValueError(f"Unknown package extension kind: {kind}") from exc
        if contract is not None and contract.kinds and (typed_target or kind is not None):
            if kind is None:
                raise ValueError(f'Package port "{target}" requires an extension kind')
            if kind not in contract.kinds:
                raise ValueError(f'Package port "{target}" does not accept kind "{kind.value}"')
        if contract is not None and contract.cardinality == "single" and self.extensions.get(target):
            raise ValueError(f"Package port accepts only one provider: {target}")
        contribution = _ExtensionValue(extension.value, kind, getattr(extension, "owner", None))
        for subscriber in self.extension_subscribers.get(target, ()):
            if self._subscriber_matches(subscriber, contribution):
                subscriber.callback(contribution.value)
        self.extensions.setdefault(target, []).append(contribution)

    def subscribe_extensions(self, target: str | PackagePort, subscriber: Any, *, required: bool = False) -> None:
        if not callable(subscriber):
            raise ValueError("Extension target and callable subscriber are required")
        port_owner = target.owner if isinstance(target, PackagePort) else None
        target = self._extension_target(target)
        contract = self.port_contracts.get(target)
        if contract is not None and contract.cardinality == "single" and len(self.extensions.get(target, ())) > 1:
            raise ValueError(f"Package port accepts only one provider: {target}")
        subscription = _ExtensionSubscriber(subscriber, port_owner)
        for contribution in self.extensions.get(target, ()):
            if self._subscriber_matches(subscription, contribution):
                subscriber(contribution.value)
        self.extension_subscribers.setdefault(target, []).append(subscription)
        if required:
            self.required_ports.add((target, port_owner))

    def validate_ports(self) -> None:
        missing = sorted(
            port for port, owner in self.required_ports
            if not any(
                self._owner_matches(owner, contribution.owner)
                for contribution in self.extensions.get(port, ())
            )
        )
        if missing:
            raise ValueError(f"Required package ports have no provider: {missing}")

    def extension_values(self, target: str | PackagePort) -> tuple[Any, ...]:
        owner = target.owner if isinstance(target, PackagePort) else None
        target = self._extension_target(target)
        contract = self.port_contracts.get(target)
        values = self.extensions.get(target, ())
        if contract is not None and contract.cardinality == "single" and len(values) > 1:
            raise ValueError(f"Package port accepts only one provider: {target}")
        return tuple(
            contribution.value for contribution in values
            if self._owner_matches(owner, contribution.owner)
        )

    def unhandled_extensions(self) -> dict[str, int]:
        """Return extension targets that have no installed consumer."""
        return {
            target: sum(
                1 for contribution in values
                if not any(self._subscriber_matches(subscriber, contribution)
                           for subscriber in self.extension_subscribers.get(target, ()))
            )
            for target, values in self.extensions.items()
            if any(not any(self._subscriber_matches(subscriber, contribution)
                           for subscriber in self.extension_subscribers.get(target, ()))
                   for contribution in values)
        }

    @staticmethod
    def _owner_matches(subscriber_owner: str | None, extension_owner: str | None) -> bool:
        return extension_owner is None or extension_owner == subscriber_owner

    @classmethod
    def _subscriber_matches(cls, subscriber: _ExtensionSubscriber, contribution: _ExtensionValue) -> bool:
        return cls._owner_matches(subscriber.owner, contribution.owner)

    def add_cli(self, command: Any) -> None:
        self.cli.append(command)

    def add_action(self, action: Any) -> None:
        name = getattr(action, "name", None)
        if name:
            previous = self._actions_by_name.get(name)
            if previous in self.actions:
                self.actions.remove(previous)
            self._actions_by_name[name] = action
        self.actions.append(action)

    def get_action(self, name: str) -> Any | None:
        if name in self._actions_by_name:
            return self._actions_by_name[name]
        for action in self.actions:
            if getattr(action, "name", None) == name:
                self._actions_by_name[name] = action
                return action
        return None

    def add_sql(self, item: Any) -> None:
        self.sql.append(item)

    def add_package(self, namespace: str, contract: dict[str, Any]) -> None:
        self.packages[namespace] = dict(contract)

    def add_inspection_provider(self, namespace: str, provider: Any) -> None:
        self.inspection_providers[namespace] = provider

    def add_doctor_provider(self, namespace: str, provider: Any) -> None:
        self.doctor_providers[namespace] = provider

    def add_generator_provider(self, provider: Any) -> None:
        self.generator_registry.register(provider)

    def emit_event(self, key: str, payload: Any) -> None:
        if key not in self.events:
            self.events[key] = []
        self.events[key].append(payload)

    def get_events(self, key: str) -> list[Any]:
        return list(self.events.get(key, []))


_fallback_registry = ApplicationRegistry()


def get_application_registry(app=None, create: bool = True) -> ApplicationRegistry:
    if app is None:
        return _fallback_registry
    registry = getattr(app, "__muscles_registry__", None)
    if registry is None and create:
        registry = ApplicationRegistry()
        setattr(app, "__muscles_registry__", registry)
    return registry or _fallback_registry
