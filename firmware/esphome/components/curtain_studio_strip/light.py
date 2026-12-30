"""A WS2805 strip as a light: red, green, blue, warm white and cold white in every piece, on one pin (docs/wled-strips.md)."""

from itertools import permutations

from esphome import pins
import esphome.codegen as cg
from esphome.components import esp32, esp32_rmt, light, socket, web_server_base
from esphome.components.web_server_base import CONF_WEB_SERVER_BASE_ID
import esphome.config_validation as cv
from esphome.const import (
    CONF_COLD_WHITE_COLOR_TEMPERATURE,
    CONF_MAX_CURRENT,
    CONF_NUM_LEDS,
    CONF_NUMBER,
    CONF_OUTPUT_ID,
    CONF_PIN,
    CONF_RMT_SYMBOLS,
    CONF_WARM_WHITE_COLOR_TEMPERATURE,
)

AUTO_LOAD = ["socket", "web_server_base"]
DEPENDENCIES = ["esp32", "network"]

CONF_CHANNEL_ORDER = "channel_order"
# WW is the warm white and CW the cold one.
ORDERS = {
    "".join(colours) + whites: [*(colours.index(colour) for colour in "RGB"), *places]
    for colours in permutations("RGB")
    for whites, places in (("WWCW", (3, 4)), ("CWWW", (4, 3)))
}

strip_ns = cg.esphome_ns.namespace("curtain_studio_strip")
Strip = strip_ns.class_("Strip", light.AddressableLight)


def _consume_sockets(config):
    socket.consume_sockets(2, "curtain_studio_strip", socket.SocketType.UDP)(config)
    web_server_base.add_httpd_clients(2, "curtain_studio_strip")
    return config


CONFIG_SCHEMA = cv.All(
    cv.require_esphome_version(2026, 12, 0),
    # Their pulse generator runs at 80 MHz, from which the times in strip.cpp follow.
    esp32.only_on_variant(
        supported=[esp32.VARIANT_ESP32, esp32.VARIANT_ESP32S2, esp32.VARIANT_ESP32S3, esp32.VARIANT_ESP32C3],
        msg_prefix="The strip for Curtain Studio",
    ),
    light.ADDRESSABLE_LIGHT_SCHEMA.extend(
        {
            cv.GenerateID(CONF_OUTPUT_ID): cv.declare_id(Strip),
            cv.GenerateID(CONF_WEB_SERVER_BASE_ID): cv.use_id(web_server_base.WebServerBase),
            cv.Required(CONF_PIN): pins.internal_gpio_output_pin_schema,
            # The pieces between two cutting marks. Each has one chip and one colour.
            cv.Required(CONF_NUM_LEDS): cv.int_range(min=1, max=1000),
            # What the strip's power supply can give. A brighter picture is dimmed as a whole.
            cv.Required(CONF_MAX_CURRENT): cv.All(cv.current, cv.Range(min=0.1, max=30.0)),
            cv.Optional(CONF_CHANNEL_ORDER, default="RGBWWCW"): cv.enum(ORDERS, upper=True),
            cv.Optional(CONF_COLD_WHITE_COLOR_TEMPERATURE, default="6500 K"): cv.color_temperature,
            cv.Optional(CONF_WARM_WHITE_COLOR_TEMPERATURE, default="2700 K"): cv.color_temperature,
            cv.SplitDefault(CONF_RMT_SYMBOLS, esp32=192, esp32_s2=192, esp32_s3=192, esp32_c3=96): cv.int_range(min=48),
        }
    ).extend(cv.COMPONENT_SCHEMA),
    esp32_rmt.request_rmt_channel("TX", 800.0),
    _consume_sockets,
)

FINAL_VALIDATE_SCHEMA = esp32_rmt.final_validate_rmt_channels


async def to_code(config):
    esp32.include_builtin_idf_component("esp_driver_rmt")
    var = cg.new_Pvariable(config[CONF_OUTPUT_ID])
    await light.register_light(var, config)
    await cg.register_component(var, config)
    esp32_rmt.register_rmt_channel(config)
    count = config[CONF_NUM_LEDS]
    cg.add(var.set_web_server(await cg.get_variable(config[CONF_WEB_SERVER_BASE_ID])))
    cg.add(var.set_pin(config[CONF_PIN][CONF_NUMBER]))
    cg.add(var.set_rmt_symbols(config[CONF_RMT_SYMBOLS]))
    cg.add(var.set_max_current(round(config[CONF_MAX_CURRENT] * 1000)))
    cg.add(var.set_order(*ORDERS[str(config[CONF_CHANNEL_ORDER])]))
    cg.add(var.set_white_temperatures(config[CONF_COLD_WHITE_COLOR_TEMPERATURE], config[CONF_WARM_WHITE_COLOR_TEMPERATURE]))
    cg.add(var.set_led_data(light.static_led_buffer(config[CONF_OUTPUT_ID], count, 3), count))
