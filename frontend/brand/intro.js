(() => {
    const script = document.currentScript;
    const preview = script.hasAttribute("data-preview");
    const reduced = matchMedia("(prefers-reduced-motion: reduce)");
    const key = "fq.intro.seen";
    const mark = new URL("intro.png", script.src);

    function play(next) {
        if (!window.HTMLDialogElement || reduced.matches && !preview) {
            next?.();
            return;
        }
        if (document.querySelector(".fq-intro[open]")) return;
        if (!preview) {
            try {
                if (!next && sessionStorage.getItem(key)) return;
                sessionStorage.setItem(key, "1");
            } catch {
                if (!next) return;
            }
        }

        const scene = document.createElement("dialog");
        scene.className = "fq-intro";
        if (next) scene.classList.add("fq-intro-launch");
        scene.setAttribute("aria-label", "FaultQuorum intro");
        scene.innerHTML = `
          <div class="fq-stage">
            <div class="fq-orbit" aria-hidden="true">
              <i></i><i></i><i></i>
              <div class="fq-tile"><img alt=""></div>
            </div>
            <strong>FaultQuorum</strong>
            <span>Made by <b>Dhruvvv</b></span>
          </div>`;
        let leaving = false;
        const exit = () => {
            if (!next) {
                scene.close();
            } else if (!leaving) {
                leaving = true;
                next();
            }
        };
        const logo = scene.querySelector("img");
        logo.onerror = exit;
        logo.src = mark;
        scene.addEventListener("cancel", event => event.preventDefault());
        document.body.append(scene);
        if (next) document.body.classList.add("fq-launching");
        scene.showModal();
        const timer = setTimeout(exit, 2950);
        function cleanup() {
            clearTimeout(timer);
            scene.remove();
            document.body.classList.remove("fq-launching");
            window.removeEventListener("pageshow", restore);
        }
        function restore(event) {
            if (event.persisted) cleanup();
        }
        scene.onclose = cleanup;
        if (next) window.addEventListener("pageshow", restore);
    }

    if (script.hasAttribute("data-launch")) {
        const link = document.querySelector("[data-fq-launch]");
        link?.addEventListener("click", event => {
            if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return;
            event.preventDefault();
            play(() => location.assign(link.href));
        });
    } else {
        if (preview) document.getElementById("replay").onclick = () => play();
        play();
    }
})();
