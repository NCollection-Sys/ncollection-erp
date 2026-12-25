import { Interaction } from "@web/public/interaction";
import { registry } from "@web/core/registry";

const STEP = 96; // the narrowest place one module needs, in pixels

/** Decoration on the sign-in panel: a curve through the modules. As many as fit are shown. */
export class LoginNet extends Interaction {
    static selector = ".o_nc_login__net";

    start() {
        const observer = new ResizeObserver(() => this.draw());
        observer.observe(this.el);
        this.registerCleanup(() => observer.disconnect());
    }

    draw() {
        const { clientWidth: width, clientHeight: height } = this.el;
        const nodes = [...this.el.querySelectorAll(".o_nc_login__node")];
        if (!width || !nodes.length) {
            return;
        }
        const count = Math.max(1, Math.min(nodes.length, Math.floor(width / STEP)));
        const middle = height * 0.42;
        const points = Array.from({ length: count }, (_, i) => [
            (width * (i + 0.5)) / count,
            middle + (i % 2 ? 1 : -1) * height * 0.2,
        ]);
        let from = [-20, middle];
        let path = `M${from[0]} ${from[1]}`;
        for (const to of [...points, [width + 20, middle]]) {
            const half = (from[0] + to[0]) / 2;
            path += ` C ${half} ${from[1]}, ${half} ${to[1]}, ${to[0]} ${to[1]}`;
            from = to;
        }
        for (const line of this.el.querySelectorAll("path")) {
            line.setAttribute("d", path);
        }
        const rtl = getComputedStyle(this.el).direction === "rtl";
        nodes.forEach((node, i) => {
            node.classList.toggle("o_nc_placed", i < count);
            if (i < count) {
                const [x, y] = points[rtl ? count - 1 - i : i];
                node.style.left = `${x}px`;
                node.style.top = `${y}px`;
                node.firstElementChild.style.animationDelay = `${i * -0.7}s`;
            }
        });
    }
}

registry.category("public.interactions").add("ncollection_branding.login_net", LoginNet);
