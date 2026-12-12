import { Component, onMounted, proxy, useProps } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

const model = "gt.artwork.dashboard";

export class ArtworkDashboard extends Component {
    static template = "gt_artwork_proof_approval.Dashboard";
    props = useProps(standardActionServiceProps);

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

