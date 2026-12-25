"""Test suite for SdlRegistry.

This module tests the registry that each system uses to look up processes by name.
"""

from pysdl import (
    SdlProcess,
    SdlRegistry,
    SdlSignal,
    SdlStartSignal,
    SdlSystem,
    on,
    start,
)


class Service(SdlProcess):
    """Process to register names for."""

    @on(start, SdlStartSignal)
    async def begin(self, _: SdlSignal) -> None:
        pass


class TestSdlRegistry:
    """Test cases for SdlRegistry class."""

    async def test_each_system_has_its_own(self) -> None:
        """Test that names do not leak between systems."""
        first, second = SdlSystem(), SdlSystem()
        first.registry.add("database", "Db(1.0)")

        assert first.registry.get("database") == "Db(1.0)"
        assert second.registry.get("database") is None

    def test_add_and_get_string_value(self) -> None:
        """Test adding and retrieving a string value."""
        registry = SdlRegistry()
        registry.add("test_key", "test_value")
        value = registry.get("test_key")
        assert value == "test_value"

    def test_add_and_get_int_value(self) -> None:
        """Test adding and retrieving an integer value."""
        registry = SdlRegistry()
        registry.add("count", 42)
        value = registry.get("count")
        assert value == 42

    def test_add_and_get_dict_value(self) -> None:
        """Test adding and retrieving a dictionary value."""
        registry = SdlRegistry()
        test_dict = {"name": "test", "value": 123}
        registry.add("config", test_dict)
        value = registry.get("config")
        assert value == test_dict
        assert value["name"] == "test"

    def test_add_and_get_list_value(self) -> None:
        """Test adding and retrieving a list value."""
        registry = SdlRegistry()
        test_list = [1, 2, 3, 4, 5]
        registry.add("numbers", test_list)
        value = registry.get("numbers")
        assert value == test_list

    def test_overwrite_existing_key(self) -> None:
        """Test that adding a key twice overwrites the previous value."""
        registry = SdlRegistry()
        registry.add("key", "value1")
        registry.add("key", "value2")
        value = registry.get("key")
        assert value == "value2"

    def test_multiple_keys(self) -> None:
        """Test storing multiple key-value pairs."""
        registry = SdlRegistry()
        registry.add("key1", "value1")
        registry.add("key2", "value2")
        registry.add("key3", "value3")
        assert registry.get("key1") == "value1"
        assert registry.get("key2") == "value2"
        assert registry.get("key3") == "value3"

    def test_get_unknown_key_returns_none(self) -> None:
        """Test that an unregistered name gives None."""
        assert SdlRegistry().get("nonexistent") is None

    def test_remove(self) -> None:
        """Test removing a name."""
        registry = SdlRegistry()
        registry.add("key", "value")

        assert registry.remove("key") is True
        assert registry.get("key") is None
        assert registry.remove("key") is False

    async def test_stopping_a_process_removes_only_its_names(self) -> None:
        """Test names by PID and by process, including names that were replaced."""
        system = SdlSystem()
        first = await Service.create(None, system=system)
        second = await Service.create(None, system=system)
        registry = system.registry
        registry.add("by_pid", first.pid())
        registry.add("by_process", first)
        registry.add("replaced", first.pid())
        registry.add("replaced", second.pid())
        registry.add("removed", first)
        assert registry.remove("removed")
        registry.add("other", second)

        first.terminate()

        assert registry.get("by_pid") is None
        assert registry.get("by_process") is None
        assert registry.get("replaced") == second.pid()
        assert registry.get("other") is second

        second.terminate()
        assert registry._registry == {}
        assert registry._names == {}
