/** @odoo-module **/

import { Component, useRef, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { rpc } from "@web/core/network/rpc";
import { useService } from "@web/core/utils/hooks";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
import { useX2ManyCrud } from "@web/views/fields/relational_utils";

function humanBytes(bytes) {
    const val = Number(bytes || 0);
    if (!val || val <= 0) {
        return "";
    }
    const units = ["B", "KB", "MB", "GB", "TB"];
    let size = val;
    let idx = 0;
    while (size >= 1024 && idx < units.length - 1) {
        size /= 1024;
        idx += 1;
    }
    return idx === 0 ? `${Math.round(size)} B` : `${size.toFixed(2)} ${units[idx]}`;
}

async function uploadFileInChunks({ file, targetModel, resId, onProgress, abortSignal }) {
    const numericResId = Number.isInteger(resId) && resId > 0 ? resId : 0;
    const initRes = await rpc("/kms_lms/upload/init", {
        filename: file.name,
        file_size: file.size,
        target_model: targetModel,
        res_id: numericResId,
        mimetype: file.type || "",
    });
    if (!initRes || !initRes.ok) {
        throw new Error((initRes && initRes.error) || _t("Failed to initialize chunked upload."));
    }

    const uploadId = initRes.upload_id;
    const chunkSize = initRes.chunk_size || 16 * 1024 * 1024;
    let offset = 0;

    try {
        while (offset < file.size) {
            if (abortSignal.aborted) {
                throw new Error("UPLOAD_ABORTED");
            }
            const end = Math.min(offset + chunkSize, file.size);
            const slice = file.slice(offset, end);

            let sent = false;
            let lastErr = null;
            for (let attempt = 0; attempt < 3; attempt++) {
                if (abortSignal.aborted) {
                    throw new Error("UPLOAD_ABORTED");
                }
                const fd = new FormData();
                fd.append("csrf_token", odoo.csrf_token);
                fd.append("upload_id", uploadId);
                fd.append("offset", String(offset));
                fd.append("chunk", slice, file.name);
                try {
                    const resp = await fetch("/kms_lms/upload/chunk", {
                        method: "POST",
                        body: fd,
                        credentials: "same-origin",
                    });
                    const body = await resp.json();
                    if (!resp.ok || !body || !body.ok) {
                        throw new Error((body && body.error) || `HTTP ${resp.status}`);
                    }
                    sent = true;
                    break;
                } catch (err) {
                    lastErr = err;
                    if (attempt < 2) {
                        await new Promise((r) => setTimeout(r, 800 * (attempt + 1)));
                    }
                }
            }
            if (!sent) {
                throw lastErr || new Error(_t("Chunk upload failed."));
            }
            offset = end;
            if (onProgress) {
                onProgress(offset, file.size);
            }
        }

        const doneRes = await rpc("/kms_lms/upload/complete", {
            upload_id: uploadId,
            res_id: numericResId,
        });
        if (!doneRes || !doneRes.ok) {
            throw new Error((doneRes && doneRes.error) || _t("Failed to finalize upload."));
        }
        return doneRes;
    } catch (err) {
        await rpc("/kms_lms/upload/abort", { upload_id: uploadId }).catch(() => {});
        throw err;
    }
}

export class KmsChunkedVideoField extends Component {
    static template = "bunna_kms_lms.KmsChunkedVideoField";
    static props = {
        ...standardFieldProps,
    };

    setup() {
        this.notification = useService("notification");
        this.fileInputRef = useRef("fileInput");
        this.abortCtrl = { aborted: false };
        this.state = useState({
            uploading: false,
            fileName: "",
            uploadedBytes: 0,
            totalBytes: 0,
            percent: 0,
        });
    }

    get hasFile() {
        const d = this.props.record.data;
        return Boolean(d[this.props.name] || d.video_file || d.video_filename);
    }

    get displayName() {
        const d = this.props.record.data;
        return d.video_filename || _t("Uploaded Video File");
    }

    get displaySize() {
        const d = this.props.record.data;
        if (d.file_size_bytes) {
            return humanBytes(d.file_size_bytes);
        }
        if (d.file_size_mb) {
            return `${Number(d.file_size_mb).toFixed(2)} MB`;
        }
        return "";
    }

    get progressLabel() {
        return `${this.state.percent}% (${humanBytes(this.state.uploadedBytes)} / ${humanBytes(this.state.totalBytes)})`;
    }

    onTriggerSelect() {
        if (this.fileInputRef.el) {
            this.fileInputRef.el.click();
        }
    }

    onCancelUpload() {
        this.abortCtrl.aborted = true;
    }

    async onClearFile() {
        const changes = {
            [this.props.name]: false,
            video_filename: false,
            video_file: false,
        };
        if ("file_size_bytes" in this.props.record.fields) {
            changes.file_size_bytes = 0;
        }
        await this.props.record.update(changes);
    }

    async onFileChange(ev) {
        const file = ev.target.files && ev.target.files[0];
        if (!file) {
            return;
        }
        this.abortCtrl = { aborted: false };
        this.state.uploading = true;
        this.state.fileName = file.name;
        this.state.uploadedBytes = 0;
        this.state.totalBytes = file.size;
        this.state.percent = 0;

        try {
            const res = await uploadFileInChunks({
                file,
                targetModel: this.props.record.resModel,
                resId: this.props.record.resId || 0,
                abortSignal: this.abortCtrl,
                onProgress: (done, total) => {
                    this.state.uploadedBytes = done;
                    this.state.totalBytes = total;
                    this.state.percent = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 100;
                },
            });

            const updates = {
                [this.props.name]: res.storage_relpath,
                video_filename: res.filename,
                video_file: false,
            };
            if ("file_size_bytes" in this.props.record.fields) {
                updates.file_size_bytes = res.file_size_bytes;
            }
            if ("mimetype" in this.props.record.fields && res.mimetype) {
                updates.mimetype = res.mimetype;
            }
            if ("duration_seconds" in this.props.record.fields && res.duration_seconds > 0) {
                updates.duration_seconds = res.duration_seconds;
            }
            await this.props.record.update(updates);
            this.notification.add(
                _t("Video '%(name)s' (%(size)s) uploaded successfully.", {
                    name: res.filename,
                    size: humanBytes(res.file_size_bytes),
                }),
                { type: "success" }
            );
        } catch (err) {
            if (err && err.message === "UPLOAD_ABORTED") {
                this.notification.add(_t("Video upload cancelled."), { type: "warning" });
            } else {
                this.notification.add((err && err.message) || _t("Video upload failed."), {
                    title: _t("Upload Error"),
                    type: "danger",
                });
            }
        } finally {
            this.state.uploading = false;
            ev.target.value = "";
        }
    }
}

export class KmsChunkedMany2ManyBinaryField extends Component {
    static template = "bunna_kms_lms.KmsChunkedMany2ManyBinaryField";
    static props = {
        ...standardFieldProps,
        className: { type: String, optional: true },
    };

    setup() {
        this.notification = useService("notification");
        this.operations = useX2ManyCrud(() => this.props.record.data[this.props.name], true);
        this.fileInputRef = useRef("fileInput");
        this.abortCtrl = { aborted: false };
        this.state = useState({
            uploading: false,
            statusLabel: "",
            uploadedBytes: 0,
            totalBytes: 0,
            percent: 0,
        });
    }

    get uploadText() {
        return this.props.record.fields[this.props.name].string || _t("Upload Files");
    }

    get files() {
        return this.props.record.data[this.props.name].records.map((record) => ({
            ...record.data,
            id: record.resId,
        }));
    }

    get progressLabel() {
        return `${this.state.percent}% (${humanBytes(this.state.uploadedBytes)} / ${humanBytes(this.state.totalBytes)})`;
    }

    isImage(file) {
        return Boolean(file.mimetype && file.mimetype.startsWith("image/"));
    }

    isVideo(file) {
        const mime = (file.mimetype || "").toLowerCase();
        const name = (file.name || "").toLowerCase();
        return mime.startsWith("video/") || /\.(mp4|webm|mov|mkv|avi|m4v|ogg|ogv|3gp)$/.test(name);
    }

    formatFileSize(file) {
        const bytes = file.kms_file_size_bytes || file.file_size || 0;
        return humanBytes(bytes);
    }

    onTriggerSelect() {
        if (this.fileInputRef.el) {
            this.fileInputRef.el.click();
        }
    }

    onCancelUpload() {
        this.abortCtrl.aborted = true;
    }

    async onFileRemove(deleteId) {
        const record = this.props.record.data[this.props.name].records.find(
            (r) => r.resId === deleteId
        );
        if (record) {
            this.operations.removeRecord(record);
        }
    }

    async onFileChange(ev) {
        const files = [...(ev.target.files || [])];
        if (!files.length) {
            return;
        }
        this.abortCtrl = { aborted: false };
        this.state.uploading = true;

        try {
            for (let i = 0; i < files.length; i++) {
                const file = files[i];
                this.state.statusLabel = `(${i + 1}/${files.length}) ${file.name}`;
                this.state.uploadedBytes = 0;
                this.state.totalBytes = file.size;
                this.state.percent = 0;

                const res = await uploadFileInChunks({
                    file,
                    targetModel: this.props.record.resModel,
                    resId: this.props.record.resId || 0,
                    abortSignal: this.abortCtrl,
                    onProgress: (done, total) => {
                        this.state.uploadedBytes = done;
                        this.state.totalBytes = total;
                        this.state.percent = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 100;
                    },
                });
                if (res && res.attachment && res.attachment.id) {
                    await this.operations.saveRecord([res.attachment.id]);
                }
            }
            this.notification.add(_t("File(s) uploaded successfully."), { type: "success" });
        } catch (err) {
            if (err && err.message === "UPLOAD_ABORTED") {
                this.notification.add(_t("File upload cancelled."), { type: "warning" });
            } else {
                this.notification.add((err && err.message) || _t("File upload failed."), {
                    title: _t("Upload Error"),
                    type: "danger",
                });
            }
        } finally {
            this.state.uploading = false;
            ev.target.value = "";
        }
    }
}

registry.category("fields").add("kms_chunked_video", {
    component: KmsChunkedVideoField,
    displayName: _t("Chunked Video Upload"),
    supportedTypes: ["char"],
});

registry.category("fields").add("kms_chunked_many2many_binary", {
    component: KmsChunkedMany2ManyBinaryField,
    displayName: _t("Chunked Multi-File Upload"),
    supportedTypes: ["many2many"],
    isEmpty: () => false,
    relatedFields: [
        { name: "name", type: "char" },
        { name: "mimetype", type: "char" },
        { name: "kms_file_size_bytes", type: "float" },
        { name: "file_size", type: "integer" },
    ],
    extractProps: ({ attrs }) => ({
        className: attrs.class,
    }),
});
