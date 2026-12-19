"""The schedule with a curtain at home and one in the garage (docs/adr/004)."""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.scheduler import RETRY_AFTER, Scheduler, rule_applies
from custom_components.curtain_studio.switch import ScheduleSwitch

from .conftest import GARAGE, HOME

ALL_DAY = {"days": [0, 1, 2, 3, 4, 5, 6], "start": "00:00", "end": "24:00"}
SCENE = {"type": "scene", "scene": 7}
OFF = {"type": "off"}


def rule(name: str, action: dict[str, Any], curtain: Any = None, **extra: Any) -> dict[str, Any]:
    return {"name": name, "action": action, "curtain": curtain, **ALL_DAY, **extra}


@pytest.fixture
async def scheduler(hass: HomeAssistant, curtains) -> Scheduler:
    sched = Scheduler(hass)
    await sched.async_load()
    hass.data[DOMAIN]["scheduler"] = sched
    return sched


def last_action(curtain) -> dict[str, Any] | None:
    return curtain.engine.played[-1][0] if curtain.engine.played else None


def test_rule_applies() -> None:
    assert rule_applies({"curtain": None}, HOME)
    assert rule_applies({"curtain": [GARAGE]}, GARAGE.lower())
    assert not rule_applies({"curtain": [GARAGE]}, HOME)
    assert rule_applies({"curtain": GARAGE}, GARAGE)  # 2.3.0 stored one address string
    assert rule_applies({"curtain": [GARAGE]}, None)  # "any curtain" for the global status


async def test_a_rule_for_the_garage_leaves_the_house_alone(hass: HomeAssistant, curtains, scheduler) -> None:
    await scheduler.save({"enabled": True, "rules": [rule("Garage scene", SCENE, [GARAGE.lower()])]})
    assert last_action(curtains["garage"]) == SCENE
    assert curtains["home"].engine.played == []
    assert scheduler.config["rules"][0]["curtain"] == [GARAGE]


async def test_a_rule_without_curtains_reaches_both(hass: HomeAssistant, curtains, scheduler) -> None:
    await scheduler.save({"enabled": True, "rules": [rule("Everywhere", SCENE)]})
    assert last_action(curtains["home"]) == SCENE
    assert last_action(curtains["garage"]) == SCENE


async def test_each_curtain_can_switch_the_schedule_off(hass: HomeAssistant, curtains, scheduler) -> None:
    await scheduler.save({"enabled": True, "rules": [rule("Everywhere", SCENE)]})
    curtains["home"].engine.played.clear()
    curtains["garage"].engine.played.clear()

    await scheduler.set_enabled(False, [GARAGE])
    assert scheduler.enabled_for(HOME) and not scheduler.enabled_for(GARAGE)
    # Resume re-applies on the house only; the garage keeps what it shows.
    await scheduler.resume()
    assert last_action(curtains["home"]) == SCENE
    assert curtains["garage"].engine.played == []

    switch = ScheduleSwitch(curtains["garage"].engine)
    switch.hass = hass
    assert switch.is_on is False
    assert ScheduleSwitch(curtains["home"].engine).__class__  # entity builds for a second curtain


async def test_main_switch_resets_every_curtain(hass: HomeAssistant, curtains, scheduler) -> None:
    await scheduler.save({"enabled": True, "rules": []})
    await scheduler.set_enabled(False, [GARAGE])
    await scheduler.set_enabled(False)
    assert not scheduler.enabled_for(HOME) and not scheduler.enabled_for(GARAGE)
    await scheduler.set_enabled(True)
    assert scheduler.enabled_for(HOME) and scheduler.enabled_for(GARAGE)
    assert scheduler.config["curtains"] == {}


async def test_own_fallback_overrides_the_shared_one(hass: HomeAssistant, curtains, scheduler) -> None:
    """Outside the rules the house shows a scene and the garage switches off."""
    await scheduler.save(
        {"enabled": True, "rules": [], "fallback": SCENE, "curtains": {GARAGE.lower(): {"fallback": OFF}}}
    )
    assert last_action(curtains["home"]) == SCENE
    assert last_action(curtains["garage"]) == OFF


async def test_own_fallback_of_nothing_keeps_what_is_shown(hass: HomeAssistant, curtains, scheduler) -> None:
    await scheduler.save({"enabled": True, "rules": [], "fallback": SCENE, "curtains": {GARAGE: {"fallback": None}}})
    assert last_action(curtains["home"]) == SCENE
    assert curtains["garage"].engine.played == []
    assert scheduler.fallback_for(GARAGE) is None
    assert scheduler.fallback_for(HOME) == SCENE


async def test_status_is_reported_per_curtain(hass: HomeAssistant, curtains, scheduler) -> None:
    await scheduler.save({"enabled": True, "rules": [rule("Garage scene", SCENE, [GARAGE])]})
    per = scheduler.status["curtains"]
    assert per[GARAGE]["active"] == "Garage scene"
    assert per[HOME]["active"] is None
    switch = ScheduleSwitch(curtains["home"].engine)
    switch.hass = hass
    assert switch.extra_state_attributes["active"] is None


async def test_rules_from_version_2_3_load(hass: HomeAssistant, hass_storage, curtains) -> None:
    """2.3.0 stored one address string per rule and no per-curtain settings."""
    hass_storage[f"{DOMAIN}.schedule"] = {
        "version": 1,
        "key": f"{DOMAIN}.schedule",
        "data": {
            "enabled": True,
            "rules": [{"id": "r1", "enabled": True, "brightness": None, **rule("Old", SCENE, GARAGE.lower())}],
            "fallback": None,
        },
    }
    sched = Scheduler(hass)
    await sched.async_load()
    assert sched.config["rules"][0]["curtain"] == [GARAGE]
    assert sched.config["curtains"] == {}
    assert sched.enabled_for(HOME) and sched.enabled_for(GARAGE)


async def test_bad_per_curtain_settings_are_refused(hass: HomeAssistant, curtains, scheduler) -> None:
    with pytest.raises(ValueError):
        await scheduler.save({"curtains": {GARAGE: {"fallback": {"type": "nonsense"}}}})
    with pytest.raises(ValueError):
        await scheduler.save({"curtains": [GARAGE]})


@pytest.mark.parametrize("fallback", [OFF, SCENE])
async def test_a_failed_switch_off_is_tried_again(hass: HomeAssistant, curtains, scheduler, fallback) -> None:
    """Owner report, 2026-12-19: the schedule did not switch the curtain off; he had to press Off himself.
    Switching off (and a built-in scene) moves the engine's job serial before the Bluetooth command, so when
    the curtain was out of reach the scheduler compared the old serial, never saw its own failure and never
    tried again."""
    garage = curtains["garage"].engine
    garage.fail = HomeAssistantError("The curtain did not confirm the command")
    await scheduler.save({"enabled": True, "rules": [], "fallback": fallback})
    assert garage.played == []
    assert "did not confirm" in garage.status["error"]

    # The curtain is back in reach; the next tick within the retry pause leaves it alone...
    garage.fail = None
    await scheduler.tick()
    assert garage.played == []

    # ...and once the pause is over the fallback is applied again.
    scheduler._applied[GARAGE]["at"] -= RETRY_AFTER  # noqa: SLF001
    await scheduler.tick()
    assert last_action(curtains["garage"]) == fallback


async def test_no_retry_after_the_owner_took_over(hass: HomeAssistant, curtains, scheduler) -> None:
    """A failed switch-off is not repeated over something the owner started on the curtain since."""
    garage = curtains["garage"].engine
    garage.fail = HomeAssistantError("not connected")
    await scheduler.save({"enabled": True, "rules": [], "fallback": OFF})
    garage.fail = None
    await garage.play(SCENE, origin="manual")
    garage.status["error"] = None

    scheduler._applied[GARAGE]["at"] -= RETRY_AFTER  # noqa: SLF001
    await scheduler.tick()
    assert last_action(curtains["garage"]) == SCENE
