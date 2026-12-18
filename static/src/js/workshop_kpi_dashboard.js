/** @odoo-module **/

import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { WorkshopChart } from "./workshop_chart";

const emptyKpi = () => ({
    date_from: "",
    date_to: "",
    currency: "",
    turnaround: {
        hours: 0,
        job_count: 0,
        total_hours: 0,
        labels: [],
        by_type: [],
        trend_labels: [],
        trend: [],
        domain: [],
    },
    ftfr: {
        percent: 0,
        jobs_ok: 0,
        jobs_total: 0,
        target: 90,
        on_target: true,
        domain: [],
        domain_all: [],
    },
    utilization: {
        percent: 0,
        productive_hours: 0,
        available_hours: 0,
        labels: [],
        productive: [],
        available: [],
        domain: [],
    },
    rework: {
        percent: 0,
        jobs_rework: 0,
        jobs_total: 0,
        target: 5,
        on_target: true,
        cost: 0,
        labels: [],
        cost_by_type: [],
        domain: [],
    },
    revenue_per_type: {
        labels: [],
        revenue: [],
        per_job: [],
        counts: [],
        overall_per_job: 0,
        domain: [],
    },
    volume: {
        vehicles_received: 0,
        punch_completed: 0,
        trend_labels: [],
        vehicles: [],
        punch: [],
        domain_vehicles: [],
        domain_punch: [],
    },
    efficiency: {
        standard_hours: 0,
        actual_hours: 0,
        percent: false,
        variance: 0,
        technicians: [],
    },
});

function round1(value) {
    return Math.round((Number(value) || 0) * 10) / 10;
}

function efficiencyShape(raw) {
    const technicians = (raw.technicians || []).map((row) => {
        const standard = round1(row.standard);
        const actual = round1(row.actual);
        const scale = Math.max(standard, actual, 0.1);
        const percent = actual > 0 ? round1((standard / actual) * 100) : null;
        let tone = "none";
        if (percent !== null) {
            if (percent >= 100) {
                tone = "good";
            } else if (percent >= 85) {
                tone = "ok";
            } else {
                tone = "slow";
            }
        }
        const variance = round1(actual - standard);
        return {
            id: row.id,
            name: row.name,
            standard,
            actual,
            percent,
            tone,
            variance,
            role: row.role || "",
            standardWidth: (standard / scale) * 100,
            actualWidth: (actual / scale) * 100,
        };
    });
    const standard = round1(
        raw.standard_hours ?? technicians.reduce((sum, row) => sum + row.standard, 0)
    );
    const actual = round1(
        raw.actual_hours ?? technicians.reduce((sum, row) => sum + row.actual, 0)
    );
    return {
        standard_hours: standard,
        actual_hours: actual,
        percent: actual > 0 ? round1((standard / actual) * 100) : null,
        variance: round1(actual - standard),
        technicians,
    };
}

function currentYearMonth() {
    const now = new Date();
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
}

function monthBounds(yearMonth) {
    const [year, month] = (yearMonth || currentYearMonth()).split("-").map(Number);
    const last = new Date(year, month, 0).getDate();
    const mm = String(month).padStart(2, "0");
    return {
        date_from: `${year}-${mm}-01`,
        date_to: `${year}-${mm}-${String(last).padStart(2, "0")}`,
    };
}

export class WorkshopKpiDashboard extends Component {
    static template = "workshop_management.WorkshopKpiDashboard";
    static components = { WorkshopChart };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({
            loading: true,
            kpiMonth: currentYearMonth(),
            kpi: emptyKpi(),
            efficiency: efficiencyShape({}),
        });
        onWillStart(async () => {
            await this.loadKpiData();
        });
    }

    get ftfrCardClass() {
        return `o_kanban_record o_kanban_global_click ${this.kpiCardClass(this.state.kpi.ftfr.on_target, true)}`;
    }

    get reworkCardClass() {
        return `o_kanban_record o_kanban_global_click ${this.kpiCardClass(this.state.kpi.rework.on_target, true)}`;
    }

    kpiCardClass(onTarget, invertWarning = false) {
        if (onTarget) {
            return "o_workshop_kpi_card o_workshop_kpi_card--success";
        }
        return invertWarning
            ? "o_workshop_kpi_card o_workshop_kpi_card--danger"
            : "o_workshop_kpi_card o_workshop_kpi_card--warning";
    }

    formatHours(value) {
        return Number(value || 0).toLocaleString(undefined, {
            minimumFractionDigits: 1,
            maximumFractionDigits: 1,
        });
    }

    formatMoney(value) {
        return Number(value || 0).toLocaleString(undefined, {
            minimumFractionDigits: 2,
            maximumFractionDigits: 2,
        });
    }

    varianceLabel(value, actual) {
        if (!actual) {
            return "No time logged";
        }
        const hours = this.formatHours(Math.abs(value || 0));
        if (!value) {
            return "On standard";
        }
        return value < 0 ? `${hours} h under standard` : `${hours} h over standard`;
    }

    efficiencyDomain(dateFrom, dateTo) {
        const start = `${dateFrom} 00:00:00`;
        const end = `${dateTo} 23:59:59`;
        return [
            "|",
            ["technician_id", "!=", false],
            ["assistant_technician_id", "!=", false],
            ["state", "!=", "draft"],
            "|",
            "&",
            ["date_start", ">=", start],
            ["date_start", "<=", end],
            "&",
            ["date_start", "=", false],
            "&",
            ["create_date", ">=", start],
            ["create_date", "<=", end],
        ];
    }

    async fetchEfficiency(dateFrom, dateTo) {
        const domain = this.efficiencyDomain(dateFrom, dateTo);
        const records = await this.orm.searchRead(
            "workshop.work.order",
            domain,
            ["technician_id", "assistant_technician_id", "planned_hours", "actual_hours"]
        );
        const byTech = new Map();
        const addHours = (person, record, asAssistant) => {
            if (!person) {
                return;
            }
            const current = byTech.get(person[0]) || {
                id: person[0],
                name: person[1],
                standard: 0,
                actual: 0,
                lead: false,
                assistant: false,
            };
            current.standard += record.planned_hours || 0;
            current.actual += record.actual_hours || 0;
            if (asAssistant) {
                current.assistant = true;
            } else {
                current.lead = true;
            }
            byTech.set(person[0], current);
        };
        for (const record of records) {
            addHours(record.technician_id, record, false);
            if (
                record.assistant_technician_id
                && (!record.technician_id || record.assistant_technician_id[0] !== record.technician_id[0])
            ) {
                addHours(record.assistant_technician_id, record, true);
            }
        }
        for (const row of byTech.values()) {
            if (row.lead && row.assistant) {
                row.role = "Lead & Assistant";
            } else if (row.assistant) {
                row.role = "Assistant";
            } else {
                row.role = "Technician";
            }
        }
        const technicians = [...byTech.values()].sort(
            (left, right) => right.standard - left.standard || left.name.localeCompare(right.name)
        );
        return efficiencyShape({
            standard_hours: records.reduce((sum, row) => sum + (row.planned_hours || 0), 0),
            actual_hours: records.reduce((sum, row) => sum + (row.actual_hours || 0), 0),
            technicians,
        });
    }

    async loadKpiData() {
        this.state.loading = true;
        try {
            const { date_from, date_to } = monthBounds(this.state.kpiMonth);
            const result = await this.orm.call("workshop.job.order", "get_kpi_framework", [], {
                date_from,
                date_to,
            });
            this.state.kpi = { ...emptyKpi(), ...result };
            if (result.efficiency?.technicians) {
                this.state.efficiency = efficiencyShape(result.efficiency);
            } else {
                this.state.efficiency = await this.fetchEfficiency(date_from, date_to);
            }
        } catch (error) {
            console.error("Error loading workshop KPI dashboard:", error);
            this.state.kpi = emptyKpi();
            this.state.efficiency = efficiencyShape({});
        } finally {
            this.state.loading = false;
        }
    }

    onKpiMonthChange(ev) {
        this.state.kpiMonth = ev.target.value || currentYearMonth();
        this.loadKpiData();
    }

    openAction(resModel, domain, name) {
        this.action.doAction({
            type: "ir.actions.act_window",
            name,
            res_model: resModel,
            views: [
                [false, "list"],
                [false, "form"],
            ],
            domain: domain || [],
        });
    }

    openKpiTurnaround() {
        this.openAction("workshop.job.order", this.state.kpi.turnaround.domain, "Job Turnaround");
    }

    openKpiFtfr() {
        this.openAction("workshop.job.order", this.state.kpi.ftfr.domain, "First Time Fix Jobs");
    }

    openKpiUtilization() {
        this.openAction("workshop.work.order", this.state.kpi.utilization.domain, "Technician Utilization");
    }

    openKpiEfficiency(technician) {
        const { date_from, date_to } = monthBounds(this.state.kpiMonth);
        const domain = this.efficiencyDomain(date_from, date_to);
        if (technician?.id) {
            domain.unshift(["technician_id", "=", technician.id]);
        }
        this.openAction(
            "workshop.work.order",
            domain,
            technician?.name ? `${technician.name} — Standard vs Actual` : "Technician Efficiency"
        );
    }

    openKpiReworkJobs() {
        this.openAction("workshop.job.order", this.state.kpi.rework.domain, "Jobs With Rework");
    }

    openKpiRevenue() {
        this.openAction("workshop.job.order", this.state.kpi.revenue_per_type.domain, "Revenue per Job Type");
    }

    openKpiVehicles() {
        this.openAction("workshop.request", this.state.kpi.volume.domain_vehicles, "Vehicles Received");
    }

    openKpiPunch() {
        this.openAction("workshop.job.order", this.state.kpi.volume.domain_punch, "Punch Jobs Completed");
    }
}

registry.category("actions").add("workshop_kpi_dashboard_tags", WorkshopKpiDashboard);
