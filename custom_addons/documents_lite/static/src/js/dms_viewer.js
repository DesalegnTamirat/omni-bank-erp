import { Component, onMounted, onPatched, onWillStart, onWillUnmount, useEffect, useRef, useState } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { _t } from "@web/core/l10n/translation";
import { rpc } from "@web/core/network/rpc";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";
import { hidePDFJSButtons } from "@web/core/utils/pdfjs";

const ADMIN_GROUP = "documents_lite.group_dms_manager";
const IMAGE_EXTENSIONS = new Set(["png", "jpg", "jpeg", "gif", "webp", "bmp", "svg"]);
const OFFICE_EXTENSIONS = new Set(["xls", "xlsx", "ods", "csv", "doc", "docx", "odt", "rtf", "ppt", "pptx", "odp"]);
const OFFICE_MIMETYPES = new Set([
    "text/csv",
    "application/msword",
    "application/vnd.ms-excel",
    "application/vnd.ms-powerpoint",
    "application/rtf",
    "text/rtf",
]);

/** What the browser or built-in server previewer can render inline. */
export function dmsKind(mimetype, extension = "") {
    const m = (mimetype || "").toLowerCase();
    const ext = (extension || "").toLowerCase();
    if (m.startsWith("image/") || IMAGE_EXTENSIONS.has(ext)) {
        return "image";
    }
    if (m === "application/pdf" || ext === "pdf") {
        return "pdf";
    }
    if (m.startsWith("video/")) {
        return "video";
    }
    if (m.startsWith("audio/")) {
        return "audio";
    }
    if (
        OFFICE_EXTENSIONS.has(ext) ||
        OFFICE_MIMETYPES.has(m) ||
        m.includes("officedocument") ||
        m.includes("opendocument")
    ) {
        return "office";
    }
    if (m.startsWith("text/") || m === "application/json" || ext === "txt") {
        return "text";
    }
    return "other";
}

export function formatSize(bytes) {
    if (!bytes) {
        return "";
    }
    const units = ["B", "KB", "MB", "GB"];
    let i = 0;
    let n = bytes;
    while (n >= 1024 && i < units.length - 1) {
        n /= 1024;
        i++;
    }
    return `${n >= 10 || i === 0 ? Math.round(n) : n.toFixed(1)} ${units[i]}`;
}

/** Plain description of a dms.document record, whatever view it comes from. */
export function dmsDocFromRecord(record) {
    const d = record.data;
    const fileName = d.file_name || d.name || "";
    return {
        id: record.resId,
        name: d.name || fileName,
        fileName,
        mimetype: d.mimetype,
        extension: d.extension || (fileName.includes(".") ? fileName.split(".").pop().toLowerCase() : ""),
        size: d.file_size,
        checksum: d.checksum,
        allowDownload: d.allow_download !== false,
        hasPassword: Boolean(d.has_password),
        folder: m2oName(d.folder_id),
        addedBy: m2oName(d.create_uid),
        modified: formatWhen(d.write_date),
    };
}

/** Display name of a many2one value, whatever shape the web client gives it. */
function m2oName(value) {
    if (!value) {
        return "";
    }
    return Array.isArray(value) ? value[1] || "" : value.display_name || value.name || "";
}

function formatWhen(value) {
    if (!value) {
        return "";
    }
    try {
        return value.toLocaleString
            ? value.toLocaleString({ year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })
            : String(value);
    } catch {
        return "";
    }
}

export function dmsPreviewUrl(doc) {
    return doc.previewUrl || `/dms/preview/${doc.id}?unique=${doc.checksum || ""}`;
}

export function dmsPdfViewerUrl(doc) {
    return `/web/static/lib/pdfjs/web/viewer.html?file=${encodeURIComponent(dmsPreviewUrl(doc))}`;
}

export function dmsOfficePreviewUrl(doc) {
    return doc.officePreviewUrl || `/dms/preview_office/${doc.id}?unique=${doc.checksum || ""}`;
}

/** Open the full-screen viewer on a record, with its siblings for next / previous. */
export function openDmsViewer(dialog, record) {
    const root = record.model?.root;
    const records = root?.records?.some((r) => r.resId === record.resId) ? root.records : [record];
    dialog.add(DmsViewer, {
        docs: records.map(dmsDocFromRecord),
        index: Math.max(
            0,
            records.findIndex((r) => r.resId === record.resId)
        ),
    });
}

export function useDmsIsAdmin() {
    const state = useState({ isAdmin: false });
    onWillStart(async () => {
        state.isAdmin = await user.hasGroup(ADMIN_GROUP);
    });
    return state;
}

export class DmsViewer extends Component {
    static template = "documents_lite.Viewer";
    static components = { Dialog };
    static props = {
        docs: Array,
        index: { type: Number, optional: true },
        close: Function,
    };

    setup() {
        this.action = useService("action");
        this.imgRef = useRef("img");
        this.pdfFrameRef = useRef("pdfFrame");
        this.stripRef = useRef("strip");
        this.state = useState({
            index: this.props.index || 0,
            loading: true,
            zoom: 1,
            fitWidth: 0,
            showInfo: false,
            unlockedIds: {},
            passwordInput: "",
            passwordError: "",
            unlocking: false,
        });
        this.admin = useDmsIsAdmin();
        this.shownIndex = -1;
        this.onKeydown = (ev) => {
            if (ev.target?.tagName === "INPUT" || ev.target?.tagName === "TEXTAREA") {
                return;
            }
            if (ev.key === "ArrowRight") {
                this.next();
            } else if (ev.key === "ArrowLeft") {
                this.prev();
            } else if (this.kind === "image" && (ev.key === "+" || ev.key === "=")) {
                this.zoomIn();
            } else if (this.kind === "image" && ev.key === "-") {
                this.zoomOut();
            } else if (this.kind === "image" && ev.key === "0") {
                this.resetZoom();
            }
        };
        useEffect(
            () => {
                if (this.pdfFrameRef.el) {
                    hidePDFJSButtons(this.pdfFrameRef.el, {
                        hideDownload: true,
                        hidePrint: !this.canDownload,
                    });
                }
            },
            () => [this.state.index, this.isLocked]
        );
        onMounted(() => {
            document.addEventListener("keydown", this.onKeydown);
            this.state.showInfo = window.innerWidth >= 1200;
            this.scrollStrip();
        });
        onPatched(() => this.scrollStrip());
        onWillUnmount(() => document.removeEventListener("keydown", this.onKeydown));
    }

    // ------------------------------------------------------------ current document
    get doc() {
        return this.props.docs[this.state.index];
    }
    get isLocked() {
        return Boolean(this.doc.hasPassword && !this.state.unlockedIds[this.doc.id]);
    }
    get kind() {
        return dmsKind(this.doc.mimetype, this.doc.extension);
    }
    get src() {
        return dmsPreviewUrl(this.doc);
    }
    get pdfSrc() {
        return dmsPdfViewerUrl(this.doc);
    }
    get officeSrc() {
        return dmsOfficePreviewUrl(this.doc);
    }
    get canDownload() {
        if (this.doc.canDownload !== undefined) {
            return Boolean(this.doc.canDownload);
        }
        return this.doc.allowDownload || this.admin.isAdmin;
    }
    get canOpenDetails() {
        return this.admin.isAdmin && !this.doc.hideDetails;
    }
    get downloadUrl() {
        return this.doc.downloadUrl || `/dms/download/${this.doc.id}`;
    }
    get sizeLabel() {
        return formatSize(this.doc.size);
    }
    get counter() {
        return this.props.docs.length > 1 ? `${this.state.index + 1} / ${this.props.docs.length}` : "";
    }
    get hasMany() {
        return this.props.docs.length > 1;
    }
    get metaLine() {
        const doc = this.doc;
        return [(doc.extension || "").toUpperCase(), this.sizeLabel, doc.folder, this.counter]
            .filter(Boolean)
            .join("  ·  ");
    }
    get infoRows() {
        const doc = this.doc;
        const rows = [
            [_t("Name"), doc.name],
            [_t("File"), doc.fileName !== doc.name ? doc.fileName : ""],
            [_t("Folder"), doc.folder],
            [_t("Type"), doc.extension ? doc.extension.toUpperCase() : ""],
            [_t("Size"), this.sizeLabel],
            [_t("Modified"), doc.modified],
            [_t("Added by"), doc.addedBy],
            [_t("Download"), this.canDownload ? _t("Allowed") : _t("Disabled")],
        ];
        return rows.filter(([, value]) => value).map(([label, value]) => ({ label, value }));
    }
    get showSpinner() {
        return !this.isLocked && this.state.loading && ["image", "pdf", "text", "office"].includes(this.kind);
    }
    get noPreviewText() {
        return _t("No preview is available for this type of file.");
    }

    // ------------------------------------------------------------ navigation
    goTo(index) {
        this.state.index = index;
        this.state.zoom = 1;
        this.state.loading = true;
        this.state.passwordInput = "";
        this.state.passwordError = "";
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
                document_id: this.doc.id,
                password: this.state.passwordInput,
            });
            if (res?.ok) {
                this.state.unlockedIds[this.doc.id] = true;
                this.state.passwordInput = "";
                this.state.loading = true;
            } else {
                this.state.passwordError = res?.error || _t("Incorrect password. Please try again.");
            }
        } catch {
            this.state.passwordError = _t("Unable to verify password.");
        } finally {
            this.state.unlocking = false;
        }
    }
    next() {
        this.goTo((this.state.index + 1) % this.props.docs.length);
    }
    prev() {
        const n = this.props.docs.length;
        this.goTo((this.state.index - 1 + n) % n);
    }
    onLoaded() {
        this.state.loading = false;
    }
    toggleInfo() {
        this.state.showInfo = !this.state.showInfo;
    }
    thumbUrl(doc) {
        if (doc.hasPassword && !this.state.unlockedIds[doc.id]) {
            return false;
        }
        if (doc.thumbUrl !== undefined) {
            return doc.thumbUrl;
        }
        return dmsKind(doc.mimetype, doc.extension) === "image"
            ? `/web/image/dms.document/${doc.id}/thumbnail?unique=${doc.checksum || ""}`
            : false;
    }
    scrollStrip() {
        if (this.shownIndex === this.state.index) {
            return;
        }
        this.shownIndex = this.state.index;
        const active = this.stripRef.el?.querySelector(".o_dms_thumb_active");
        active?.scrollIntoView({ inline: "center", block: "nearest" });
    }

    // ------------------------------------------------------------ image zoom
    get zoomLabel() {
        return `${Math.round(this.state.zoom * 100)}%`;
    }
    get imgStyle() {
        return this.state.zoom > 1 && this.state.fitWidth
            ? `width:${Math.round(this.state.fitWidth * this.state.zoom)}px;max-width:none;max-height:none;`
            : "";
    }
    measureFit() {
        if (this.state.zoom === 1 && this.imgRef.el) {
            this.state.fitWidth = this.imgRef.el.getBoundingClientRect().width;
        }
    }
    zoomIn() {
        this.measureFit();
        this.state.zoom = Math.min(4, this.state.zoom + 0.5);
    }
    zoomOut() {
        this.state.zoom = Math.max(1, this.state.zoom - 0.5);
    }
    resetZoom() {
        this.state.zoom = 1;
    }
    toggleZoom() {
        if (this.state.zoom === 1) {
            this.measureFit();
            this.state.zoom = 2;
        } else {
            this.state.zoom = 1;
        }
    }

    // ------------------------------------------------------------ misc
    onContextMenu(ev) {
        if (!this.canDownload) {
            ev.preventDefault();
        }
    }
    openDetails() {
        const resId = this.doc.id;
        this.props.close();
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "dms.document",
            res_id: resId,
            views: [[false, "form"]],
            target: "current",
        });
    }
}

registry.category("actions").add("dms_open_viewer", async (env, action) => {
    const docId = action.params?.document_id;
    if (!docId) {
        return;
    }
    const rows = await env.services.orm.read("dms.document", [docId], [
        "name",
        "file_name",
        "mimetype",
        "extension",
        "file_size",
        "checksum",
        "allow_download",
        "has_password",
        "folder_id",
        "create_uid",
        "write_date",
    ]);
    if (!rows.length) {
        return;
    }
    openDmsViewer(env.services.dialog, { resId: rows[0].id, data: rows[0] });
});
