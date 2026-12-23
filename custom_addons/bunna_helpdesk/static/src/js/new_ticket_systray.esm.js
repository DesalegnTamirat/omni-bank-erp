/** @odoo-module **/

import { Component } from "@odoo/owl";
import { registry } from "@web/core/registry";

export class HelpdeskNewTicketSystray extends Component {
    static template = "bunna_helpdesk.NewTicketSystray";
    static props = {};

    onClickNewTicket() {
        window.location.href = "/new/ticket";
    }
}

registry.category("systray").add(
    "bunna_helpdesk.NewTicketSystray",
    { Component: HelpdeskNewTicketSystray },
    { sequence: 60 }
);
