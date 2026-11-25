/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { TimeOffCalendarYearRenderer } from "@hr_holidays/views/calendar/year/calendar_year_renderer";
import { useDebounced } from "@web/core/utils/timing";
import { useEffect } from "@odoo/owl";

patch(TimeOffCalendarYearRenderer.prototype, {
    setup() {
        super.setup();

        const updateAllSizes = useDebounced(
            () => {
                if (this.rootRef && this.rootRef.el) {
                    this.updateSize();
                    for (const fc of Object.values(this.fcs || {})) {
                        if (fc && fc.api && typeof fc.api.updateSize === "function") {
                            fc.api.updateSize();
                        }
                    }
                }
            },
            50,
            { immediate: true, trailing: true }
        );

        const resizeObserver = new ResizeObserver(updateAllSizes);

        useEffect(
            (el) => {
                if (!el) return;
                resizeObserver.observe(el);
                if (el.parentElement) {
                    resizeObserver.observe(el.parentElement);
                }
                // Trigger immediate updates on initial mount and layout completion
                requestAnimationFrame(() => updateAllSizes());
                setTimeout(() => updateAllSizes(), 100);
                setTimeout(() => updateAllSizes(), 300);
                setTimeout(() => updateAllSizes(), 600);

                return () => {
                    resizeObserver.disconnect();
                };
            },
            () => [this.rootRef.el]
        );
    },
});
