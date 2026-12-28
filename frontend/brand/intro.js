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
        const exit = () => scene.close();
        const logo = scene.querySelector("img");
        logo.onerror = exit;
        logo.src = mark;
        scene.addEventListener("cancel", event => event.preventDefault());
        document.body.append(scene);
        scene.showModal();
        const timer = setTimeout(exit, 2950);
        scene.onclose = () => {
            clearTimeout(timer);
            scene.remove();
            next?.();
        };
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
