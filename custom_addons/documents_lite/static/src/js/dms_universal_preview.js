import { _t } from "@web/core/l10n/translation";
import { rpc } from "@web/core/network/rpc";
import { registry } from "@web/core/registry";
import { session } from "@web/session";
import { useService } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";
import { user } from "@web/core/user";
import { getReportUrl } from "@web/webclient/actions/reports/utils";
import { BinaryField } from "@web/views/fields/binary/binary_field";
import { Many2ManyBinaryField } from "@web/views/fields/many2many_binary/many2many_binary_field";
import { DmsViewer, dmsKind } from "./dms_viewer";

function isUniversalPreviewEnabled() {
    return session.dms_universal_preview_enabled !== false;
}

function getExtension(fileName) {
    if (!fileName || !fileName.includes(".")) {
        return "";
    }
    return fileName.split(".").pop().toLowerCase();
}

function buildFieldDownloadUrl(model, resId, fieldName, fileNameField, fileName) {
    const params = new URLSearchParams({
        model,
        id: String(resId),
        field: fieldName,
        download: "true",
    });
    if (fileNameField) {
        params.set("filename_field", fileNameField);
    }
    if (fileName) {
        params.set("filename", fileName);
    }
    return `/web/content?${params.toString()}`;
}

function parseWebContentUrl(rawUrl) {
    if (!rawUrl || typeof rawUrl !== "string") {
        return null;
    }
    let url;
    try {
        url = new URL(rawUrl, window.location.origin);
    } catch {
        return null;
    }
    if (url.origin !== window.location.origin) {
        return null;
    }
    // Never intercept explicit DMS downloads
    if (url.pathname.startsWith("/dms/download/")) {
        return null;
    }
    // Case 1: /web/content/<attachment_id>
    const attMatch = url.pathname.match(/^\/web\/content\/(\d+)\/?$/);
    if (attMatch) {
        const attId = parseInt(attMatch[1], 10);
        const filename = url.searchParams.get("filename") || "";
        return { kind: "attachment", attId, filename, originalUrl: url.pathname + url.search };
    }
    // Case 2: /web/content/ir.attachment/<id>/datas
    const irAttMatch = url.pathname.match(/^\/web\/content\/ir\.attachment\/(\d+)\/datas\/?$/);
    if (irAttMatch) {
        const attId = parseInt(irAttMatch[1], 10);
        const filename = url.searchParams.get("filename") || "";
        return { kind: "attachment", attId, filename, originalUrl: url.pathname + url.search };
    }
    // Case 3: /web/content?model=...&id=...&field=...
    if (url.pathname === "/web/content" || url.pathname === "/web/content/") {
        const model = url.searchParams.get("model");
        const idStr = url.searchParams.get("id");
        const field = url.searchParams.get("field");
        if (model && idStr && /^\d+$/.test(idStr) && field) {
            return {
                kind: "field",
                model,
                resId: parseInt(idStr, 10),
                field,
                filenameField: url.searchParams.get("filename_field") || "",
                filename: url.searchParams.get("filename") || "",
                originalUrl: url.pathname + url.search,
            };
        }
    }
    return null;
}

async function openUniversalAttachmentPreview(env, attId, fallbackName, downloadUrl) {
    let fileName = fallbackName || `attachment_${attId}`;
    let mimetype = "";
    let size = 0;
    try {
        const rows = await env.services.orm.read("ir.attachment", [attId], ["name", "mimetype", "file_size"]);
        if (rows?.length) {
            fileName = rows[0].name || fileName;
            mimetype = rows[0].mimetype || "";
            size = rows[0].file_size || 0;
        }
    } catch {
        // Fallback to URL metadata
    }
    const extension = getExtension(fileName);
    const previewUrl = `/dms/universal/preview/attachment/${attId}`;
    env.services.dialog.add(DmsViewer, {
        docs: [
            {
                id: `att_${attId}`,
                name: fileName,
                fileName,
                mimetype,
                extension,
                size,
                previewUrl,
                officePreviewUrl: `/dms/universal/preview_office/attachment/${attId}`,
                downloadUrl: downloadUrl || `/web/content/${attId}?download=true`,
                thumbUrl: dmsKind(mimetype, extension) === "image" ? `/web/image/${attId}` : false,
                canDownload: true,
                allowDownload: true,
                hasPassword: false,
                hideDetails: true,
            },
        ],
        index: 0,
    });
}

async function openUniversalFieldPreview(env, model, resId, fieldName, fileNameField, fallbackName, downloadUrl) {
    let fileName = fallbackName || fieldName;
    let mimetype = "";
    let extension = getExtension(fileName);
    let size = 0;
    try {
        const meta = await rpc("/dms/universal/field_meta", {
            model,
            res_id: resId,
            field: fieldName,
            filename_field: fileNameField || false,
        });
        if (meta?.enabled === false) {
            env.services.notification.add(_t("Universal document preview is disabled in Documents Configuration."), {
                type: "warning",
            });
            return;
        }
        if (meta?.found) {
            fileName = meta.fileName || fileName;
            mimetype = meta.mimetype || "";
            extension = meta.extension || getExtension(fileName);
            size = meta.size || 0;
        }
    } catch {
        // Fall back to filename-based preview descriptor
    }
    const qs = fileNameField ? `?filename_field=${encodeURIComponent(fileNameField)}` : "";
    const previewUrl = `/dms/universal/preview/field/${encodeURIComponent(model)}/${resId}/${encodeURIComponent(fieldName)}${qs}`;
    const officePreviewUrl = `/dms/universal/preview_office/field/${encodeURIComponent(model)}/${resId}/${encodeURIComponent(fieldName)}${qs}`;
    env.services.dialog.add(DmsViewer, {
        docs: [
            {
                id: `field_${model}_${resId}_${fieldName}`,
                name: fileName,
                fileName,
                mimetype,
                extension,
                size,
                previewUrl,
                officePreviewUrl,
                downloadUrl: downloadUrl || buildFieldDownloadUrl(model, resId, fieldName, fileNameField, fileName),
                thumbUrl: dmsKind(mimetype, extension) === "image" ? previewUrl : false,
                canDownload: true,
                allowDownload: true,
                hasPassword: false,
                hideDetails: true,
            },
        ],
        index: 0,
    });
}

// ---------------------------------------------------------------------------
// 1. Intercept ALL QWeb PDF report actions (e.g. Generate Minute, letters,
//    certificates, ranking reports) across every module.
// ---------------------------------------------------------------------------
registry.category("ir.actions.report handlers").add(
    "documents_lite_universal_pdf_preview",
    async (action, options, env) => {
        if (!isUniversalPreviewEnabled()) {
            return false;
        }
        if (action.report_type !== "qweb-pdf") {
            return false;
        }
        if (action.context?.bypass_universal_preview) {
            return false;
        }
        const downloadContext = { ...user.context };
        if (action.context) {
            Object.assign(downloadContext, action.context);
        }
        const pdfUrl = getReportUrl(action, "pdf", downloadContext);
        if (!pdfUrl) {
            return false;
        }
        const dlParams = new URLSearchParams({
            data: JSON.stringify([pdfUrl, action.report_type]),
            context: JSON.stringify(downloadContext),
        });
        const downloadUrl = `/report/download?${dlParams.toString()}`;
        const title = action.name || action.display_name || action.report_name || _t("Document Preview");
        const fileName = title.toLowerCase().endsWith(".pdf") ? title : `${title}.pdf`;

        env.services.dialog.add(DmsViewer, {
            docs: [
                {
                    id: `report_${action.report_name}_${Date.now()}`,
                    name: title,
                    fileName,
                    mimetype: "application/pdf",
                    extension: "pdf",
                    size: 0,
                    previewUrl: pdfUrl,
                    officePreviewUrl: pdfUrl,
                    downloadUrl,
                    thumbUrl: false,
                    canDownload: true,
                    allowDownload: true,
                    hasPassword: false,
                    hideDetails: true,
                },
            ],
            index: 0,
        });
        return true;
    },
    { sequence: 10 }
);

// ---------------------------------------------------------------------------
// 2. Intercept ir.actions.act_url download links pointing to /web/content/...
//    across all modules and open them in the preview viewer first.
// ---------------------------------------------------------------------------
registry.category("services").add("dms_universal_preview_interceptor", {
    dependencies: ["action", "dialog", "orm", "notification"],
    start(env, { action }) {
        const originalDoAction = action.doAction.bind(action);
        action.doAction = async function (actionRequest, options = {}) {
            if (
                isUniversalPreviewEnabled() &&
                actionRequest &&
                typeof actionRequest === "object" &&
                actionRequest.type === "ir.actions.act_url" &&
                !actionRequest.context?.bypass_universal_preview
            ) {
                const parsed = parseWebContentUrl(actionRequest.url);
                if (parsed) {
                    if (parsed.kind === "attachment") {
                        await openUniversalAttachmentPreview(env, parsed.attId, parsed.filename, parsed.originalUrl);
                        return;
                    }
                    if (parsed.kind === "field") {
                        await openUniversalFieldPreview(
                            env,
                            parsed.model,
                            parsed.resId,
                            parsed.field,
                            parsed.filenameField,
                            parsed.filename,
                            parsed.originalUrl
                        );
                        return;
                    }
                }
            }
            return originalDoAction(actionRequest, options);
        };
    },
});

// ---------------------------------------------------------------------------
// 3. Patch BinaryField globally (adds Preview eye button next to Download).
// ---------------------------------------------------------------------------
patch(BinaryField.prototype, {
    setup() {
        super.setup(...arguments);
        this.dialog = useService("dialog");
    },

    get canUniversalPreview() {
        return (
            isUniversalPreviewEnabled() &&
            Boolean(this.props.record.resId) &&
            !this.props.record.dirty &&
            Boolean(this.props.record.data[this.props.name])
        );
    },

    async onFilePreview() {
        if (!this.canUniversalPreview) {
            return;
        }
        const model = this.props.record.resModel;
        const resId = this.props.record.resId;
        const fieldName = this.props.name;
        const fileNameField = this.props.fileNameField || "";
        const rawName = this.props.record.data[fileNameField] || "";
        const fallbackName = typeof rawName === "string" && rawName.trim() ? rawName.trim() : fieldName;
        await openUniversalFieldPreview(
            this.env,
            model,
            resId,
            fieldName,
            fileNameField,
            fallbackName,
            buildFieldDownloadUrl(model, resId, fieldName, fileNameField, fallbackName)
        );
    },
});

// ---------------------------------------------------------------------------
// 4. Patch Many2ManyBinaryField globally (adds Preview eye button per chip).
// ---------------------------------------------------------------------------
patch(Many2ManyBinaryField.prototype, {
    setup() {
        super.setup(...arguments);
        this.dialog = useService("dialog");
    },

    get canUniversalPreview() {
        return isUniversalPreviewEnabled();
    },

    onAttachmentPreview(file) {
        if (!this.canUniversalPreview || !file?.id) {
            return;
        }
        const docs = this.files
            .filter((f) => Boolean(f?.id))
            .map((f) => {
                const fileName = f.name || `attachment_${f.id}`;
                const extension = getExtension(fileName);
                const mimetype = f.mimetype || "";
                const previewUrl = `/dms/universal/preview/attachment/${f.id}`;
                return {
                    id: `att_${f.id}`,
                    name: fileName,
                    fileName,
                    mimetype,
                    extension,
                    size: f.file_size || 0,
                    previewUrl,
                    officePreviewUrl: `/dms/universal/preview_office/attachment/${f.id}`,
                    downloadUrl: this.getUrl(f.id),
                    thumbUrl: dmsKind(mimetype, extension) === "image" ? `/web/image/${f.id}` : false,
                    canDownload: true,
                    allowDownload: true,
                    hasPassword: false,
                    hideDetails: true,
                };
            });
        const index = Math.max(
            0,
            docs.findIndex((d) => d.id === `att_${file.id}`)
        );
        this.dialog.add(DmsViewer, { docs, index });
    },
});
