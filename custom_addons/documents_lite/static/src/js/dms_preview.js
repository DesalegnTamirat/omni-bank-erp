import { Component, useEffect, useRef, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { rpc } from "@web/core/network/rpc";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { hidePDFJSButtons } from "@web/core/utils/pdfjs";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";
import {
    dmsDocFromRecord,
    dmsKind,
    dmsOfficePreviewUrl,
    dmsPdfViewerUrl,
    dmsPreviewUrl,
    openDmsViewer,
    useDmsIsAdmin,
} from "./dms_viewer";

export class DmsPreview extends Component {
    static template = "documents_lite.Preview";
    static props = {
        ...standardWidgetProps,
        pane: { type: Boolean, optional: true },
    };

    setup() {
        this.dialog = useService("dialog");
        this.admin = useDmsIsAdmin();
        this.pdfFrameRef = useRef("pdfFrame");
        this.state = useState({
            unlockedIds: {},
            passwordInput: "",
            passwordError: "",
            unlocking: false,
        });
        useEffect(
            () => {
                if (this.pdfFrameRef.el) {
                    hidePDFJSButtons(this.pdfFrameRef.el, {
                        hideDownload: true,
                        hidePrint: !this.canDownload,
                    });
                }
            },
            () => [this.docId, this.isLocked]
        );
    }

    get data() {
        return this.props.record.data;
    }

    get docId() {
        return this.props.record.resId;
    }

    get doc() {
        return dmsDocFromRecord(this.props.record);
    }

    get isLocked() {
        return Boolean(this.data.has_password && !this.state.unlockedIds[this.docId]);
    }

    get kind() {
        return dmsKind(this.data.mimetype, this.data.extension);
    }

    get src() {
        return dmsPreviewUrl(this.doc);
    }

    get canDownload() {
        return this.doc.allowDownload || this.admin.isAdmin;
    }

    get pdfSrc() {
        return dmsPdfViewerUrl(this.doc);
    }

    get officeSrc() {
        return dmsOfficePreviewUrl(this.doc);
    }

    get thumbUrl() {
        return `/web/image/dms.document/${this.docId}/thumbnail?unique=${this.data.checksum || ""}`;
    }

    get showPane() {
        return this.props.pane && this.docId && this.data.file_size;
    }

    async submitPassword(ev) {
        ev.preventDefault();
        if (this.state.unlocking) {
            return;
        }
        this.state.unlocking = true;
        this.state.passwordError = "";
        try {
            const res = await rpc("/dms/verify_password", {
                document_id: this.docId,
                password: this.state.passwordInput,
            });
            if (res?.ok) {
                this.state.unlockedIds[this.docId] = true;
                this.state.passwordInput = "";
            } else {
                this.state.passwordError = res?.error || _t("Incorrect password. Please try again.");
            }
        } catch {
            this.state.passwordError = _t("Unable to verify password.");
        } finally {
            this.state.unlocking = false;
        }
    }

    onContextMenu(ev) {
        if (!this.canDownload) {
            ev.preventDefault();
        }
    }

    open(ev) {
        ev.stopPropagation();
        openDmsViewer(this.dialog, this.props.record);
    }
}

export const dmsPreview = {
    component: DmsPreview,
    extractProps: () => ({}),
};
registry.category("view_widgets").add("dms_preview", dmsPreview);
registry.category("view_widgets").add("dms_preview_pane", {
    component: DmsPreview,
    extractProps: () => ({ pane: true }),
});
