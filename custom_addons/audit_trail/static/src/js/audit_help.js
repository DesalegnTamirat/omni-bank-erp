/** @odoo-module **/
import { registry } from "@web/core/registry";
import { Component, useState } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";

class AuditHelp extends Component {
    static template = "audit_trail.AuditHelp";

    setup() {
        this.action = useService("action");
        this.state = useState({
            search: "",
            activeSection: "all",
        });
    }

    setSection(section) {
        this.state.activeSection = section;
    }

    matches(keywords) {
        const q = (this.state.search || "").trim().toLowerCase();
        if (!q) {
            return true;
        }
        return keywords.toLowerCase().includes(q);
    }

    showSection(sectionKey, keywords) {
        if (this.state.activeSection !== "all" && this.state.activeSection !== sectionKey) {
            return false;
        }
        return this.matches(keywords);
    }

    openAction(xmlId) {
        this.action.doAction(xmlId);
    }
}

registry.category("actions").add("audit_trail.audit_help", AuditHelp);
