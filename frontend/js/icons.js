// 線條圖示（沿用設計稿）。以資料描述，由 dom.js 的 icon() 用 createElementNS 建立，不使用 innerHTML。
export const ICONS = {
  edit: {"w": 1.75, "fill": null, "els": [["path", {"d": "M12 4H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-6"}], ["path", {"d": "M18.4 2.6a2 2 0 0 1 2.9 2.9L12 14.8l-4 1 1-4Z"}]]},
  search: {"w": 1.75, "fill": null, "els": [["circle", {"cx": "11", "cy": "11", "r": "7"}], ["path", {"d": "m20 20-3.5-3.5"}]]},
  side: {"w": 1.75, "fill": null, "els": [["rect", {"x": "3", "y": "4", "width": "18", "height": "16", "rx": "3"}], ["path", {"d": "M9 4v16"}]]},
  report: {"w": 1.75, "fill": null, "els": [["path", {"d": "M4 20V10M10 20V4M16 20v-7M21 20H3"}]]},
  book: {"w": 1.75, "fill": null, "els": [["path", {"d": "M4 5.5A2.5 2.5 0 0 1 6.5 3H20v15H6.5A2.5 2.5 0 0 0 4 20.5Z"}], ["path", {"d": "M4 20.5A2.5 2.5 0 0 0 6.5 23H20v-5"}]]},
  brief: {"w": 1.75, "fill": null, "els": [["rect", {"x": "3", "y": "7", "width": "18", "height": "13", "rx": "2"}], ["path", {"d": "M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M3 13h18"}]]},
  bulb: {"w": 1.75, "fill": null, "els": [["path", {"d": "M9 18h6M10 21h4"}], ["path", {"d": "M12 3a6 6 0 0 0-3.5 10.9c.6.5 1 1.2 1 2V16h5v-.1c0-.8.4-1.5 1-2A6 6 0 0 0 12 3Z"}]]},
  chat: {"w": 1.75, "fill": null, "els": [["path", {"d": "M20 12a8 8 0 0 1-11.6 7.1L4 20l1-4.2A8 8 0 1 1 20 12Z"}]]},
  sun: {"w": 1.75, "fill": null, "els": [["circle", {"cx": "12", "cy": "12", "r": "4"}], ["path", {"d": "M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"}]]},
  moon: {"w": 1.75, "fill": null, "els": [["path", {"d": "M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5Z"}]]},
  share: {"w": 1.75, "fill": null, "els": [["path", {"d": "M12 15V3M8 7l4-4 4 4"}], ["path", {"d": "M5 12v7a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-7"}]]},
  plus: {"w": 2.0, "fill": null, "els": [["path", {"d": "M12 5v14M5 12h14"}]]},
  more: {"w": null, "fill": "currentColor", "els": [["circle", {"cx": "5", "cy": "12", "r": "1.7"}], ["circle", {"cx": "12", "cy": "12", "r": "1.7"}], ["circle", {"cx": "19", "cy": "12", "r": "1.7"}]]},
  mic: {"w": 2.0, "fill": null, "els": [["rect", {"x": "9", "y": "3", "width": "6", "height": "11", "rx": "3"}], ["path", {"d": "M5 11a7 7 0 0 0 14 0M12 18v3"}]]},
  stop: {"w": null, "fill": "currentColor", "els": [["rect", {"x": "7", "y": "7", "width": "10", "height": "10", "rx": "2"}]]},
  up: {"w": 2.2, "fill": null, "els": [["path", {"d": "M12 19V5M6 11l6-6 6 6"}]]},
  chev: {"w": 2.0, "fill": null, "els": [["path", {"d": "m6 9 6 6 6-6"}]]},
  right: {"w": 2.0, "fill": null, "els": [["path", {"d": "m9 6 6 6-6 6"}]]},
  left: {"w": 2.0, "fill": null, "els": [["path", {"d": "m15 6-6 6 6 6"}]]},
  x: {"w": 2.0, "fill": null, "els": [["path", {"d": "M6 6l12 12M18 6 6 18"}]]},
  check: {"w": 2.2, "fill": null, "els": [["path", {"d": "m5 12 4.5 4.5L19 7"}]]},
  copy: {"w": 1.75, "fill": null, "els": [["rect", {"x": "8", "y": "8", "width": "12", "height": "12", "rx": "2"}], ["path", {"d": "M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"}]]},
  speak: {"w": 1.75, "fill": null, "els": [["path", {"d": "M11 5 6 9H3v6h3l5 4Z"}], ["path", {"d": "M15.5 8.5a5 5 0 0 1 0 7M18.5 5.5a9 9 0 0 1 0 13"}]]},
  redo: {"w": 1.75, "fill": null, "els": [["path", {"d": "M20 11a8 8 0 0 0-14.6-4.5L4 8M4 4v4h4M4 13a8 8 0 0 0 14.6 4.5L20 16M20 20v-4h-4"}]]},
  trash: {"w": 1.75, "fill": null, "els": [["path", {"d": "M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"}]]},
  arrUp: {"w": 2.0, "fill": null, "els": [["path", {"d": "m6 15 6-6 6 6"}]]},
  arrDn: {"w": 2.0, "fill": null, "els": [["path", {"d": "m6 9 6 6 6-6"}]]},
  pencil: {"w": 1.75, "fill": null, "els": [["path", {"d": "M4 20h4L19 9l-4-4L4 16Z"}], ["path", {"d": "m13.5 6.5 4 4"}]]},
  heart: {"w": 1.75, "fill": null, "els": [["path", {"d": "M12 20s-7.5-4.6-7.5-10.2A4.3 4.3 0 0 1 12 7.2a4.3 4.3 0 0 1 7.5 2.6C19.5 15.4 12 20 12 20Z"}]]},
  gift: {"w": 1.75, "fill": null, "els": [["rect", {"x": "3.5", "y": "8", "width": "17", "height": "4", "rx": "1"}], ["path", {"d": "M5 12v7.5a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V12M12 8v12.5"}], ["path", {"d": "M12 8S10.6 3.5 8 3.5a2.25 2.25 0 0 0 0 4.5h4Zm0 0s1.4-4.5 4-4.5a2.25 2.25 0 0 1 0 4.5h-4Z"}]]},
  heartF: {"w": null, "fill": "currentColor", "els": [["path", {"d": "M12 20s-7.5-4.6-7.5-10.2A4.3 4.3 0 0 1 12 7.2a4.3 4.3 0 0 1 7.5 2.6C19.5 15.4 12 20 12 20Z"}]]},
  upload: {"w": 1.75, "fill": null, "els": [["path", {"d": "M12 16V4M7 9l5-5 5 5"}], ["path", {"d": "M4 16v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3"}]]},
  download: {"w": 1.75, "fill": null, "els": [["path", {"d": "M12 4v11M7 10l5 5 5-5M5 20h14"}]]},
  eye: {"w": 1.75, "fill": null, "els": [["path", {"d": "M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12Z"}], ["circle", {"cx": "12", "cy": "12", "r": "3"}]]},
  file: {"w": 1.75, "fill": null, "els": [["path", {"d": "M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8Z"}], ["path", {"d": "M14 3v5h5M9 13h6M9 17h4"}]]},
  gear: {"w": 1.75, "fill": null, "els": [["circle", {"cx": "12", "cy": "12", "r": "3"}], ["path", {"d": "M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1Z"}]]},
  lock: {"w": 1.75, "fill": null, "els": [["rect", {"x": "4", "y": "10", "width": "16", "height": "11", "rx": "2"}], ["path", {"d": "M8 10V7a4 4 0 0 1 8 0v3"}]]},
  user: {"w": 1.75, "fill": null, "els": [["circle", {"cx": "12", "cy": "8", "r": "4"}], ["path", {"d": "M4 21a8 8 0 0 1 16 0"}]]},
  target: {"w": 1.75, "fill": null, "els": [["circle", {"cx": "12", "cy": "12", "r": "9"}], ["circle", {"cx": "12", "cy": "12", "r": "5"}], ["circle", {"cx": "12", "cy": "12", "r": "1"}]]},
  sliders: {"w": 1.75, "fill": null, "els": [["path", {"d": "M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12"}], ["circle", {"cx": "16", "cy": "6", "r": "2"}], ["circle", {"cx": "10", "cy": "12", "r": "2"}], ["circle", {"cx": "18", "cy": "18", "r": "2"}]]},
  next: {"w": 1.75, "fill": null, "els": [["path", {"d": "m5 5 9 7-9 7Z"}], ["path", {"d": "M19 5v14"}]]},
  clock: {"w": 1.75, "fill": null, "els": [["circle", {"cx": "12", "cy": "12", "r": "9"}], ["path", {"d": "M12 7v5l3 2"}]]},
  folder: {"w": 1.75, "fill": null, "els": [["path", {"d": "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"}]]},
};
ICONS.pause = { w: null, fill: "currentColor", els: [["rect", { x: "7", y: "6", width: "3.5", height: "12", rx: "1" }], ["rect", { x: "13.5", y: "6", width: "3.5", height: "12", rx: "1" }]] };
ICONS.logout = { w: 1.75, fill: null, els: [["path", { d: "M15 4h3a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-3" }], ["path", { d: "M10 17l-5-5 5-5M5 12h11" }]] };
ICONS.brand = { w: 2, fill: null, els: [["path", { d: "M4 10v4M8 6v12M12 9v6M16 4v16M20 10v4" }]] };
// Google 標誌（官方四色 G）；元素自帶 fill
ICONS.google = { w: null, fill: "none", els: [
  ["path", { fill: "#4285F4", d: "M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z" }],
  ["path", { fill: "#34A853", d: "M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z" }],
  ["path", { fill: "#FBBC05", d: "M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l2.85-2.22.81-.62z" }],
  ["path", { fill: "#EA4335", d: "M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z" }],
] };
ICONS.expand = { w: 1.75, fill: null, els: [["path", { d: "M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5" }]] };
ICONS.shrink = { w: 1.75, fill: null, els: [["path", { d: "M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5" }]] };
ICONS.camera = { w: 1.75, fill: null, els: [["rect", { x: "3", y: "6", width: "13", height: "12", rx: "2" }], ["path", { d: "m16 10 5-3v10l-5-3" }]] };
ICONS.link = { w: 1.75, fill: null, els: [["path", { d: "M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1" }], ["path", { d: "M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1" }]] };
ICONS.grip = { w: null, fill: "currentColor", els: [["circle", { cx: "9", cy: "6", r: "1.6" }], ["circle", { cx: "15", cy: "6", r: "1.6" }], ["circle", { cx: "9", cy: "12", r: "1.6" }], ["circle", { cx: "15", cy: "12", r: "1.6" }], ["circle", { cx: "9", cy: "18", r: "1.6" }], ["circle", { cx: "15", cy: "18", r: "1.6" }]] };
ICONS.eyeOff = { w: 1.75, fill: null, els: [["path", { d: "M10.6 5.1A10 10 0 0 1 12 5c6.4 0 10 7 10 7a17 17 0 0 1-2.6 3.4M6.6 6.6C3.7 8.4 2 12 2 12s3.6 7 10 7a9.6 9.6 0 0 0 5.4-1.6" }], ["path", { d: "M9.9 9.9a3 3 0 0 0 4.2 4.2M3 3l18 18" }]] };
