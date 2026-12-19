/** @odoo-module **/
import { Component } from "@odoo/owl";
import { registry } from "@web/core/registry";

export class AccessDenied extends Component {
    static template = "audit_trail.AccessDenied";
    static props = ["*"];

    get params() {
        return this.props.action?.params || {};
    }

    goBack() {
        if (window.history.length > 1) {
            window.history.back();
        } else {
            this.goHome();
        }
    }

    goHome() {
        window.location.href = "/odoo";
    }
}

registry.category("actions").add("audit_trail.access_denied", AccessDenied);