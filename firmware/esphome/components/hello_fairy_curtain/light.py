"""The curtain as an addressable light: 400 LEDs, red, green and blue, on one pin with a MOSFET behind it."""

from esphome import pins
import esphome.codegen as cg
from esphome.components import esp32, esp32_rmt, light, socket
import esphome.config_validation as cv
from esphome.const import CONF_MAX_CURRENT, CONF_NUMBER, CONF_OUTPUT_ID, CONF_PIN, CONF_RMT_SYMBOLS, CONF_USE_DMA

AUTO_LOAD = ["socket"]
DEPENDENCIES = ["esp32", "network"]

LEDS = 400
CONF_BREAKS = "breaks"
CONF_BUFFER = "buffer"
CONF_FEEDS = "feeds"
CONF_LED_BOOST = "led_boost"
CONF_ONE_BREAKS = "one_breaks"
CONF_ONE_POWER = "one_power"
CONF_ZERO_POWER = "zero_power"

hello_fairy_curtain_ns = cg.esphome_ns.namespace("hello_fairy_curtain")
HelloFairyCurtain = hello_fairy_curtain_ns.class_("HelloFairyCurtain", light.AddressableLight)


def _consume_sockets(config):
    if config[CONF_BUFFER]:
        socket.consume_sockets(1, "hello_fairy_curtain", socket.SocketType.TCP_LISTEN)(config)
        socket.consume_sockets(2, "hello_fairy_curtain")(config)  # a new connection opens before the old one is closed
    return config


CONFIG_SCHEMA = cv.All(
    cv.require_esphome_version(2026, 12, 0),
    esp32.only_on_variant(supported=[esp32.VARIANT_ESP32S3], msg_prefix="The Hello Fairy curtain"),
    light.ADDRESSABLE_LIGHT_SCHEMA.extend(
        {
            cv.GenerateID(CONF_OUTPUT_ID): cv.declare_id(HelloFairyCurtain),
            cv.Required(CONF_PIN): pins.internal_gpio_output_pin_schema,
            # What the curtain may take from its 5 V. More makes it brighter, if the supply can give it (README.md).
            cv.Optional(CONF_MAX_CURRENT, default="600mA"): cv.All(cv.current, cv.Range(min=0.2, max=7.0)),
            # How much brighter an LED may be than in a curtain that is lit all over in one colour (README.md).
            cv.Optional(CONF_LED_BOOST, default=1.5): cv.float_range(min=1.0, max=3.0),
            # How long the power is off in a 0. A diode across the curtain's wires may need more (README.md).
            cv.Optional(CONF_BREAKS, default="1us"): cv.All(
                cv.positive_time_period_nanoseconds,
                cv.Range(min=cv.TimePeriod(nanoseconds=500), max=cv.TimePeriod(nanoseconds=5000)),
            ),
            # How long the power is off in a 1. 0 sets it for each picture, so that a 1 gives as much
            # light as a 0 (README.md).
            cv.Optional(CONF_ONE_BREAKS, default="0us"): cv.All(
                cv.positive_time_period_nanoseconds, cv.Range(max=cv.TimePeriod(nanoseconds=12000))
            ),
            # How long the power is on in a 0 and in a 1 (README.md)
            cv.Optional(CONF_ZERO_POWER, default="2.5us"): cv.All(
                cv.positive_time_period_nanoseconds,
                cv.Range(min=cv.TimePeriod(nanoseconds=2000), max=cv.TimePeriod(nanoseconds=4200)),
            ),
            cv.Optional(CONF_ONE_POWER, default="6.5us"): cv.All(
                cv.positive_time_period_nanoseconds,
                cv.Range(min=cv.TimePeriod(nanoseconds=5000), max=cv.TimePeriod(nanoseconds=8000)),
            ),
            # 2 with a second pair of wires to the far end of the curtain's cable (README.md)
            cv.Optional(CONF_FEEDS, default=1): cv.int_range(min=1, max=2),
            # Memory for pictures that Curtain Studio sends ahead of their time: 64 kB hold about 20 seconds of a song. 0 for none (README.md).
            cv.Optional(CONF_BUFFER, default="64kB"): cv.All(cv.validate_bytes, cv.Any(0, cv.int_range(min=32000, max=4000000))),
            # The signal must not pause while Wi-Fi is busy, so the chip reads it from memory by itself.
            cv.Optional(CONF_USE_DMA, default=True): cv.boolean,
            cv.Optional(CONF_RMT_SYMBOLS, default=1024): cv.int_range(min=48),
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
    cg.add(var.set_pin(config[CONF_PIN][CONF_NUMBER]))
    cg.add(var.set_rmt(config[CONF_RMT_SYMBOLS], config[CONF_USE_DMA]))
    cg.add(var.set_max_current(round(config[CONF_MAX_CURRENT] * 1000)))
    cg.add(var.set_boost(config[CONF_LED_BOOST]))
    cg.add(var.set_break(config[CONF_BREAKS].total_nanoseconds / 1000))
    cg.add(var.set_one_break(config[CONF_ONE_BREAKS].total_nanoseconds / 1000))
    cg.add(var.set_zero_power(config[CONF_ZERO_POWER].total_nanoseconds / 1000))
    cg.add(var.set_one_power(config[CONF_ONE_POWER].total_nanoseconds / 1000))
    cg.add(var.set_feeds(config[CONF_FEEDS]))
    cg.add(var.set_buffer(config[CONF_BUFFER]))
    cg.add(var.set_led_data(light.static_led_buffer(config[CONF_OUTPUT_ID], LEDS, 3)))
