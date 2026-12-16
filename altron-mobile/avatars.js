/* Портреты персонажей в кружке (оригинальные рисунки SVG, стилизация «под характер»).
   Классы .glow (глаза, камень) и .mouth светятся в такт голосу (CSS-переменная --lvl).
   Свою картинку можно положить в %APPDATA%\ALTRON\avatars\ultron.png — она заменит рисунок. */
(function () {
  "use strict";
  const ULTRON = `
<svg viewBox="0 0 100 100" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <radialGradient id="uBg" cx="50%" cy="40%" r="70%"><stop offset="0" stop-color="#3a0b14"/><stop offset="1" stop-color="#07030a"/></radialGradient>
    <linearGradient id="uMetal" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#d9dde3"/><stop offset=".45" stop-color="#7d838d"/><stop offset="1" stop-color="#2b2f36"/></linearGradient>
    <linearGradient id="uShade" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#000" stop-opacity=".45"/><stop offset=".5" stop-color="#000" stop-opacity="0"/><stop offset="1" stop-color="#000" stop-opacity=".55"/></linearGradient>
    <filter id="uGlow" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="1.6" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
  </defs>
  <rect width="100" height="100" fill="url(#uBg)"/>
  <!-- голова: угловатый стальной череп -->
  <path d="M50 8 L72 16 L80 36 L77 58 L68 78 L57 92 L43 92 L32 78 L23 58 L20 36 L28 16 Z" fill="url(#uMetal)"/>
  <path d="M50 8 L72 16 L80 36 L77 58 L68 78 L57 92 L43 92 L32 78 L23 58 L20 36 L28 16 Z" fill="url(#uShade)"/>
  <!-- пластины -->
  <path d="M50 9 L50 40 M28 16 L38 34 M72 16 L62 34 M23 58 L36 62 M77 58 L64 62 M36 62 L43 92 M64 62 L57 92" stroke="#1d2026" stroke-width="1.3" fill="none" opacity=".7"/>
  <path d="M30 40 L45 44 M70 40 L55 44" stroke="#1a1d22" stroke-width="3.2" stroke-linecap="round"/>
  <!-- глаза: злые красные щели -->
  <g class="glow" filter="url(#uGlow)">
    <path d="M30 46 L45 48.5 L42 52.5 L31 50 Z" fill="#ff2236"/>
    <path d="M70 46 L55 48.5 L58 52.5 L69 50 Z" fill="#ff2236"/>
  </g>
  <!-- рот: светящаяся решётка -->
  <g class="mouth" filter="url(#uGlow)">
    <path d="M38 72 Q50 77 62 72" stroke="#ff3347" stroke-width="2.2" fill="none" stroke-linecap="round"/>
    <path d="M42 73.5 L42 76 M46 74.6 L46 77.4 M50 75 L50 78 M54 74.6 L54 77.4 M58 73.5 L58 76" stroke="#ff3347" stroke-width="1.1"/>
  </g>
</svg>`;


  const SVG = { ultron: ULTRON };
  let current = null;

  window.Avatars = {
    /** Показывает портрет персонажа. imgUrl — своя картинка пользователя (если есть). */
    show(el, key, imgUrl) {
      if (!el || !SVG[key]) return;
      if (current === key && el.dataset.key === key) return;
      current = key;
      el.dataset.key = key;
      el.innerHTML = SVG[key];
      el.classList.remove("swap"); void el.offsetWidth; el.classList.add("swap");
      el.title = "Альтрон";
      if (imgUrl) {
        const img = new Image();
        img.alt = "";
        img.onload = () => { if (el.dataset.key === key) { el.innerHTML = ""; el.appendChild(img); } };
        img.src = imgUrl;
      }
    },
  };
})();
