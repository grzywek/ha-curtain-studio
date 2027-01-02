// What the card Ambience says below its buttons, for tests/test_ambience.py. It needs no browser.
import assert from "node:assert/strict";
globalThis.HTMLElement = class {};
globalThis.customElements = { define() {}, get() {} };
const { gradient, says } = await import(new URL("../../custom_components/curtain_studio/frontend/room_ambience.js", import.meta.url));

const moods = [{ id: "lagoon", name: "Lagoon", about: "Light in water.", minutes: null }];
assert.equal(says({ mood: "lagoon", moods, text: "" }), "Light in water.");
assert.equal(says({ mood: "lagoon", moods, text: "The lights are following the music." }), "Light in water. The lights are following the music.");
assert.match(says({ mood: null, moods, text: "" }), /^Light without music/);
assert.equal(gradient(["#000000", "#ffffff"]), "linear-gradient(135deg, #000000, #ffffff)");
