// Curtain Studio – an invented room for the 3D preview (docs/adr/029), shown until somebody opens a room of their own. The format: docs/room-file.md.
const box = (name, material, at, size, more = {}) => ({ name, material, at, size, ...more });

export const EXAMPLE_ROOM = {
  version: 1,
  name: "Example room",
  spaces: [{ at: [0, 0, 0], size: [5, 2.5, 3.6] }],
  materials: {
    wall: { color: "#e9e7e2" }, ceiling: { color: "#f2f1ee" }, floor: { color: "#a98a68", pattern: "planks", gloss: 0.15 }, blind: { color: "#1c1d20", pattern: "blind" },
    sofa: { color: "#8d9299", pattern: "fabric" }, cushion: { color: "#3f5560", pattern: "fabric" }, wood: { color: "#8a6242", pattern: "wood", gloss: 0.1 },
    white: { color: "#e4e4e4", gloss: 0.1 }, black: { color: "#17181a", gloss: 0.2 }, rug: { color: "#c9c4b8", pattern: "rug" }, screen: { color: "#f4f4f4" },
  },
  boxes: [
    box("floor", "floor", [0, -0.1, 0], [5, 0.1, 3.6]), box("ceiling", "ceiling", [0, 2.5, 0], [5, 0.1, 3.6]),
    box("back wall", "wall", [-0.1, 0, 0], [0.1, 2.5, 3.6]), box("window wall", "wall", [5, 0, 0], [0.1, 2.5, 3.6]),
    box("sofa wall", "wall", [0, 0, -0.1], [5, 2.5, 0.1]), box("screen wall", "wall", [0, 0, 3.6], [5, 2.5, 0.1]),
    box("blind", "blind", [4.96, 0.75, 0.9], [0.04, 1.6, 1.8]),
    box("sofa", "sofa", [2.1, 0.05, 0.05], [2.3, 0.37, 0.95]), box("sofa back", "sofa", [2.1, 0.42, 0.05], [2.3, 0.4, 0.22]),
    box("cushion", "cushion", [2.35, 0.43, 0.29], [0.5, 0.42, 0.14]), box("cushion", "cushion", [3.55, 0.43, 0.29], [0.5, 0.42, 0.14]),
    box("shelf", "wood", [2.2, 1.55, 0], [2.1, 0.32, 0.3]),
    box("rug", "rug", [1.9, 0, 1.2], [2.4, 0.012, 1.5]),
    box("table top", "wood", [2.6, 0.38, 1.5], [1.1, 0.04, 0.6]), box("table leg", "black", [2.65, 0, 1.55], [0.04, 0.38, 0.5]), box("table leg", "black", [3.61, 0, 1.55], [0.04, 0.38, 0.5]),
    box("cabinet", "white", [2.2, 0.08, 3.2], [2.2, 0.36, 0.4]), box("projection screen", "screen", [2.3, 0.72, 3.56], [2, 1.12, 0.03]),
    box("speaker", "black", [2.25, 0.44, 3.3], [0.16, 0.24, 0.2]), box("speaker", "black", [4.19, 0.44, 3.3], [0.16, 0.24, 0.2]),
    box("bookcase", "wood", [0, 0, 0.1], [0.32, 1.9, 1.1]), box("door", "white", [0, 0, 2.3], [0.03, 2.05, 0.9]),
  ],
  lights: [
    { id: "curtain", name: "Curtain", kind: "curtain", at: [4.88, 2.35, 0.8], right: [0, 0, 2], down: [0, -2, 0], lumens: 60, note: "20 × 20 LEDs, 2 × 2 m" },
    { id: "shelf", name: "Strip under the shelf", kind: "strip", from: [4.28, 1.54, 0.26], to: [2.22, 1.54, 0.26], lumens: 600, note: "WLED, 2 m" },
    { id: "screen", name: "Strip under the screen", kind: "strip", from: [4.28, 0.71, 3.56], to: [2.32, 0.71, 3.56], lumens: 600, note: "WLED, 2 m" },
    { id: "sofa-window", name: "L1 · sofa, by the window", kind: "spot", at: [4, 2.49, 0.8], lumens: 400, beam: 38, note: "GU10, 400 lm" },
    { id: "sofa-back", name: "L2 · sofa, further back", kind: "spot", at: [2.6, 2.49, 0.8], lumens: 400, beam: 38, note: "GU10, 400 lm" },
    { id: "middle", name: "L3 · middle of the room", kind: "spot", at: [1.2, 2.49, 1.8], lumens: 400, beam: 38, note: "GU10, 400 lm" },
  ],
  views: [
    { id: "curtain", name: "Curtain", eye: [0.7, 1.55, 2.5], look: [4.9, 1.25, 1.7], fov: 62 },
    { id: "sofa", name: "From the sofa", eye: [3.1, 1.05, 0.55], look: [3.3, 1.05, 3.6], fov: 72 },
    { id: "wall", name: "Sofa wall", eye: [1.1, 1.5, 3.1], look: [3.7, 1.05, 0.2], fov: 66 },
    { id: "above", name: "From above", eye: [0.2, 7.4, 6.4], look: [2.8, 0.6, 1.7], fov: 36, outside: true },
  ],
};
