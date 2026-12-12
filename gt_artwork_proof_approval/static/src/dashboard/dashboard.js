import { Component, onMounted, proxy, useProps } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

const model = "gt.artwork.dashboard";

export class ArtworkDashboard extends Component {
    static template = "gt_artwork_proof_approval.Dashboard";
    props = useProps(standardActionServiceProps);

    icons = {
        "files-o": "M8 3h9l4 4v11H8z M16 3v5h5 M4 7v14h12",
        pencil: "M4 16 16 4l4 4L8 20l-5 1z M13 7l4 4",
        "clock-o": "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M12 6v6l4 2",
        reply: "M10 5 3 12l7 7v-4q8-1 11 5-1-11-11-11z",
        check: "M3 12l6 6L21 5",
        industry: "M3 21V4h4v9l7-5v5l7-5v13z M7 17h1m4 0h1m4 0h1",
        calendar: "M3 5h18v16H3z M3 10h18 M7 3v4m10-4v4 M12 13v3m0 2v.1",
        tasks: "M3 5l2 2 3-4m3 2h10 M3 12l2 2 3-4m3 2h10 M3 19l2 2 3-4m3 2h10",
        shield: "M12 2 3 6q0 12 9 16 9-4 9-16z M12 8v5m0 3v.2",
        envelope: "M2 5h20v14H2z M2 5l10 8L22 5",
        ban: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M6 6l12 12",
        pause: "M6 4h4v16H6z M14 4h4v16h-4z",
    };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = proxy({ data: null, loading: true, error: false, filters: {}, sort: 2 });
        onMounted(() => this.refresh());
    }

    async refresh() {
        this.state.loading = true;
        this.state.error = false;
        this.state.data = null;
        try {
            this.state.data = await this.orm.call(model, "overview", [{ ...this.state.filters }]);
        } catch (error) {
            this.state.error = error.data?.name === "odoo.exceptions.AccessError" ? "access" : "load";
        } finally {
            this.state.loading = false;
        }
    }

    change(key, event) {
        const value = event.target.value;
        const f = this.state.filters;
        if (key === "company_id") {
            this.state.filters = value ? { company_id: Number(value) } : {};
        } else if (!value) {
            delete f[key];
        } else {
            f[key] = key.endsWith("_id") ? Number(value) : value;
        }
        if (key === "period" && value !== "custom") {
            delete f.start;
            delete f.end;
        }
        if (this.state.filters.period !== "custom" || (f.start && f.end && f.start <= f.end)) {
            this.refresh();
        }
    }

    clear() {
        this.state.filters = {};
        this.refresh();
    }

    async open(key) {
        const action = await this.orm.call(model, "drill", [{ ...this.state.filters }, key]);
        await this.action.doAction(action);
    }

    get incomplete() {
        const f = this.state.filters;
        return f.period === "custom" && (!f.start || !f.end || f.start > f.end);
    }

    get customers() {
        const index = this.state.sort;
        return [...this.state.data.customers].sort((a, b) => b.cells[index] - a.cells[index]);
    }
}

registry.category("actions").add("gt_artwork_proof_approval.dashboard", ArtworkDashboard);

