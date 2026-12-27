// Project a moving mesh onto the header. Stop drawing offscreen or after the reveal.
(() => {
    const canvas = document.querySelector(".trace");
    const ctx = canvas?.getContext("2d");
    if (!ctx) return;
    const reduced = matchMedia("(prefers-reduced-motion: reduce)");
    let width, height, start, frame, visible = true;
    function draw(now) {
        const t = reduced.matches ? 1 : Math.min(1, (now - start) / 4600);
        const phase = 1 - (1 - t) ** 3;
        ctx.clearRect(0, 0, width, height);
        ctx.globalCompositeOperation = "lighter";
        const steps = Math.ceil(width / 5);
        for (let row = 0; row <= 54; row++) {
            const z = row / 54;
            const ridge = row === 26;
            ctx.beginPath();
            for (let i = 0; i <= steps; i++) {
                const x = i / steps;
                const u = (x - .5) * (1.2 - z * .45) + z * .24 - .13;
                const crest = Math.exp(-90 * (u - .12) ** 2);
                const wave = Math.sin(u * 12 + phase * 3 + z * 4) * .09 +
                    Math.sin(u * 17 - phase * 2 + z * 3) * .055;
                const y = .53 + (z - .5) * .5 + wave - crest * (.4 - z * .22);
                ctx.lineTo(x * width, (.24 + .72 * y) * height);
            }
            ctx.lineWidth = ridge ? 1.7 : .85;
            ctx.strokeStyle = ridge ? "#91faff" :
                "hsla(" + (228 - z * 45) + ",100%,57%," + (.1 + .47 * Math.sin(z * Math.PI)) + ")";
            ctx.setLineDash(row % 4 === 0 ? [1, 4] : []);
            ctx.stroke();
        }
        if (t < 1 && visible && !document.hidden) frame = requestAnimationFrame(draw);
    }
    function render() {
        cancelAnimationFrame(frame);
        width = canvas.clientWidth;
        height = canvas.clientHeight;
        if (!width || !height || !visible || document.hidden) return;
        const scale = Math.min(devicePixelRatio, 2);
        canvas.width = width * scale;
        canvas.height = height * scale;
        ctx.setTransform(scale, 0, 0, scale, 0, 0);
        start ??= performance.now();
        draw(performance.now());
    }
    new ResizeObserver(render).observe(canvas);
    new IntersectionObserver(([entry]) => {
        visible = entry.isIntersecting;
        render();
    }).observe(canvas);
    reduced.addEventListener("change", render);
    document.addEventListener("visibilitychange", render);
})();
