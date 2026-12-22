"""Which curtains a call reaches (docs/adr/004)."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.curtain_studio import _register_services, on_each, resolve_engine, resolve_engines
from custom_components.curtain_studio.ble import CurtainLinkError
from custom_components.curtain_studio.const import DOMAIN

from .conftest import GARAGE, HOME


def addresses(engines) -> list[str]:
    return [e.address for e in engines]


async def test_no_curtain_means_every_curtain(hass: HomeAssistant, curtains) -> None:
    """With a curtain at home and one in the garage, an action without `curtain` reaches both."""
    assert addresses(resolve_engines(hass, None)) == [HOME, GARAGE]
    assert addresses(resolve_engines(hass, "")) == [HOME, GARAGE]
    assert addresses(resolve_engines(hass, [])) == [HOME, GARAGE]
    assert addresses(resolve_engines(hass, "all")) == [HOME, GARAGE]
    assert addresses(resolve_engines(hass, ["all", HOME])) == [HOME, GARAGE]


async def test_one_curtain_by_address_entity_or_device(hass: HomeAssistant, curtains) -> None:
    assert addresses(resolve_engines(hass, HOME.lower())) == [HOME]
    assert addresses(resolve_engines(hass, curtains["garage"].light)) == [GARAGE]
    assert addresses(resolve_engines(hass, curtains["garage"].device.id)) == [GARAGE]


async def test_a_list_keeps_order_and_drops_duplicates(hass: HomeAssistant, curtains) -> None:
    chosen = resolve_engines(hass, [curtains["garage"].device.id, HOME, curtains["garage"].light])
    assert addresses(chosen) == [GARAGE, HOME]


async def test_unknown_curtain_is_refused(hass: HomeAssistant, curtains) -> None:
    with pytest.raises(ServiceValidationError, match="Unknown curtain"):
        resolve_engines(hass, "CC:CC:CC:CC:CC:03")
    with pytest.raises(ServiceValidationError, match="Unknown curtain"):
        resolve_engines(hass, "light.not_a_curtain")


async def test_single_curtain_needs_a_choice_when_there_are_several(hass: HomeAssistant, curtains) -> None:
    """The speed test measures one Bluetooth link, so it cannot guess."""
    with pytest.raises(ServiceValidationError, match="Pick one curtain"):
        resolve_engine(hass, None)
    assert resolve_engine(hass, GARAGE).address == GARAGE


async def test_single_curtain_install_behaves_as_before(hass: HomeAssistant) -> None:
    from .conftest import FakeEngine

    hass.data.setdefault(DOMAIN, {})["engines"] = {HOME: FakeEngine(HOME, "Home")}
    assert resolve_engine(hass, None).address == HOME
    assert addresses(resolve_engines(hass, None)) == [HOME]


async def test_no_curtain_set_up(hass: HomeAssistant) -> None:
    with pytest.raises(ServiceValidationError, match="No Curtain Studio curtain"):
        resolve_engines(hass, None)


async def test_one_curtain_out_of_reach_does_not_stop_the_other(hass: HomeAssistant, curtains) -> None:
    """The garage failing must not keep the house dark, and the error names the garage."""
    curtains["garage"].engine.fail = HomeAssistantError("not connected")

    async def work(engine):
        return await engine.play({"type": "scene", "scene": 3})

    with pytest.raises(HomeAssistantError, match="Garage: not connected"):
        await on_each(hass, None, work)
    assert len(curtains["home"].engine.played) == 1


async def test_failure_on_a_single_named_curtain_keeps_its_own_error(hass: HomeAssistant, curtains) -> None:
    curtains["home"].engine.fail = ValueError("bad")
    with pytest.raises(ValueError, match="bad"):
        await on_each(hass, HOME, lambda e: e.play({"type": "off"}))


async def test_services_reach_the_named_curtains(hass: HomeAssistant, curtains) -> None:
    hass.data[DOMAIN]["scheduler"] = None
    await _register_services(hass)

    await hass.services.async_call(DOMAIN, "scene", {"scene": 5}, blocking=True)
    assert [len(c.engine.played) for c in curtains.values()] == [1, 1]

    await hass.services.async_call(
        DOMAIN, "show_effect", {"effect": "rainbow", "curtain": [curtains["garage"].device.id]}, blocking=True
    )
    assert [len(c.engine.played) for c in curtains.values()] == [1, 2]

    await hass.services.async_call(DOMAIN, "stop", {"curtain": curtains["home"].light}, blocking=True)
    assert [c.engine.stopped for c in curtains.values()] == [1, 0]


async def test_invalid_action_is_refused_before_any_curtain_plays(hass: HomeAssistant, curtains) -> None:
    hass.data[DOMAIN]["scheduler"] = None
    await _register_services(hass)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "show_effect", {"effect": "no_such_effect"}, blocking=True)
    assert all(not c.engine.played for c in curtains.values())


async def test_the_colour_test_reaches_the_named_curtain_and_says_when_it_fails(hass: HomeAssistant, curtains) -> None:
    hass.data[DOMAIN]["scheduler"] = None
    await _register_services(hass)
    shown = []

    async def works() -> None:
        shown.append("home")

    async def fails() -> None:
        raise CurtainLinkError("out of reach")

    curtains["home"].engine.color_test, curtains["garage"].engine.color_test = works, fails
    await hass.services.async_call(DOMAIN, "color_test", {"curtain": curtains["home"].light}, blocking=True)
    assert shown == ["home"]
    with pytest.raises(HomeAssistantError, match="Colour test failed: out of reach"):
        await hass.services.async_call(DOMAIN, "color_test", {"curtain": curtains["garage"].light}, blocking=True)
