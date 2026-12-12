/*
 * Matrix rain behind the page, as on the Nightfall portal login: columns of
 * characters fall down the screen, the leading one bright and the trail
 * fading out. Drawn in the theme's colours (--blue trail, --text heads), so
 * it follows light and dark. With Reduce Motion on it draws one still frame;
 * it pauses while the tab is hidden.
 */
(function () {
	var GLYPHS = "ｱｲｳｴｵｶｷｸｹｺｻｼｽｾｿﾀﾁﾂﾃﾄﾅﾆﾇﾈﾉﾊﾋﾌﾍﾎﾏﾐﾑﾒﾓﾔﾕﾖﾗﾘﾙﾚﾛﾜﾝ0123456789ABCDEF";
	var CELL = 18; // px per character, both ways
	var FPS = 30;

	var canvas = document.createElement("canvas");
	canvas.className = "matrix-rain";
	canvas.setAttribute("aria-hidden", "true");
	document.body.prepend(canvas);
	var ctx = canvas.getContext("2d");
	if (!ctx) return;

	var reduceMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
	var width = 0, height = 0, rows = 0;
	var drops = [], chars = [];
	var trail = "", head = "";

	function glyph() {
		return GLYPHS[Math.floor(Math.random() * GLYPHS.length)];
	}

	function readColours() {
		var style = getComputedStyle(document.documentElement);
		trail = style.getPropertyValue("--blue").trim() || "#81a1c1";
		head = style.getPropertyValue("--text").trim() || trail;
	}

	function newDrop(scatter) {
		return {
			// Start above the top, or anywhere on screen for the first frame
			y: scatter ? Math.random() * (rows + 20) - 20 : -Math.random() * 20,
			speed: 0.25 + Math.random() * 0.45,
			length: 8 + Math.floor(Math.random() * 18),
		};
	}

	function resize() {
		var dpr = Math.min(window.devicePixelRatio || 1, 2);
		width = canvas.clientWidth;
		height = canvas.clientHeight;
		canvas.width = Math.round(width * dpr);
		canvas.height = Math.round(height * dpr);
		ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
		ctx.font = (CELL - 4) + "px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace";
		ctx.textAlign = "center";
		ctx.textBaseline = "top";

		var columns = Math.ceil(width / CELL);
		rows = Math.ceil(height / CELL);
		drops = [];
		chars = [];
		for (var c = 0; c < columns; c++) {
			drops.push(newDrop(true));
			var column = [];
			for (var r = 0; r < rows; r++) column.push(glyph());
			chars.push(column);
		}
	}

	function draw() {
		ctx.clearRect(0, 0, width, height);
		drops.forEach(function (drop, column) {
			var top = Math.floor(drop.y);
			var x = column * CELL + CELL / 2;
			for (var i = 0; i < drop.length; i++) {
				var row = top - i;
				if (row < 0 || row >= rows) continue;
				ctx.fillStyle = i === 0 ? head : trail;
				ctx.globalAlpha = i === 0 ? 0.9 : 0.7 * (1 - i / drop.length);
				ctx.fillText(chars[column][row], x, row * CELL);
			}
		});
		ctx.globalAlpha = 1;
	}

	function step() {
		drops.forEach(function (drop, column) {
			drop.y += drop.speed;
			if (drop.y - drop.length > rows) drops[column] = newDrop(false);
			// A few characters change as they fall
			if (Math.random() < 0.08) chars[column][Math.floor(Math.random() * rows)] = glyph();
		});
	}

	readColours();
	resize();
	draw();

	// The sun/moon switch sets data-theme; the device setting can change too
	function themeChanged() {
		readColours();
		if (reduceMotion) draw();
	}
	new MutationObserver(themeChanged).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
	matchMedia("(prefers-color-scheme: light)").addEventListener("change", themeChanged);

	new ResizeObserver(function () { resize(); draw(); }).observe(canvas);

	if (reduceMotion) return;

	var last = 0;
	function loop(time) {
		requestAnimationFrame(loop);
		if (document.hidden || time - last < 1000 / FPS) return;
		last = time;
		step();
		draw();
	}
	requestAnimationFrame(loop);
})();
