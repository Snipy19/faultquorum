(() => {
    const script = document.currentScript;
    const preview = script.hasAttribute("data-preview");
    const reduced = matchMedia("(prefers-reduced-motion: reduce)");
    const key = "fq.intro.seen";
    const mark = new URL("intro.png", script.src);

    function play() {
        if (!window.HTMLDialogElement || document.querySelector(".fq-intro[open]")) return;
        if (!preview) {
            try {
                if (sessionStorage.getItem(key)) return;
                sessionStorage.setItem(key, "1");
            } catch { return; }
            if (reduced.matches) return;
        }

        const scene = document.createElement("dialog");
        scene.className = "fq-intro";
        scene.setAttribute("aria-label", "FaultQuorum intro");
        scene.innerHTML = `
          <div class="fq-stage">
            <div class="fq-orbit" aria-hidden="true">
              <i></i><i></i><i></i>
              <div class="fq-tile"><img alt=""></div>
            </div>
            <strong>FaultQuorum</strong>
            <span>Made by <b>Dhruvvv</b></span>
          </div>
          <button class="fq-control" autofocus>Skip intro ›</button>`;
        const exit = () => scene.close();
        const logo = scene.querySelector("img");
        logo.onerror = exit;
        logo.src = mark;
        scene.querySelector("button").onclick = exit;
        document.body.append(scene);
        scene.showModal();
        const timer = setTimeout(exit, 2950);
        scene.onclose = () => {
            clearTimeout(timer);
            scene.remove();
        };
    }

    if (preview) document.getElementById("replay").onclick = play;
    // Let unauthenticated visits redirect to login before playing.
    if (script.hasAttribute("data-dashboard")) {
        window.addEventListener("fq:authenticated", play, {once: true});
    } else {
        play();
    }
})();
