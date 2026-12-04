/** @odoo-module **/

import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";
import { BinaryField, binaryField } from "@web/views/fields/binary/binary_field";
import { FileUploader } from "@web/views/fields/file_handler";

const DEFAULT_MAX_FILE_SIZE = 2 * 1024 * 1024; // 2 MB

/**
 * Validates that a file does not exceed maxBytes. Shows a sticky error toast if exceeded.
 * @returns {boolean} true if valid, false if too large.
 */
function checkMaxFileSize(fileName, fileSize, maxBytes, notification) {
    if (!fileSize || fileSize <= maxBytes) {
        return true;
    }
    const maxMb = (maxBytes / (1024 * 1024)).toFixed(0);
    const fileSizeMb = (Math.ceil((fileSize / (1024 * 1024)) * 100) / 100).toFixed(2);
    notification.add(
        _t(
            "File '%(name)s' (%(size)s MB) exceeds the maximum allowed upload size of %(maxMb)s MB.",
            { name: fileName || "file", size: fileSizeMb, maxMb: maxMb }
        ),
        { type: "danger", sticky: true }
    );
    return false;
}

export class LimitedFileUploader extends FileUploader {
    static props = {
        ...FileUploader.props,
        maxFileSize: { type: Number, optional: true },
    };

    async onFileChange(ev) {
        const maxBytes = this.props.maxFileSize || DEFAULT_MAX_FILE_SIZE;
        const files = [...(ev.target?.files || [])];
        for (const file of files) {
            if (!checkMaxFileSize(file.name, file.size, maxBytes, this.notification)) {
                ev.target.value = null;
                return null;
            }
            if (this.props.acceptedFileExtensions && this.props.acceptedFileExtensions !== "*") {
                const allowedExts = this.props.acceptedFileExtensions
                    .split(",")
                    .map((ext) => ext.trim().toLowerCase())
                    .filter(Boolean);
                const fname = (file.name || "").toLowerCase();
                if (allowedExts.length && !allowedExts.some((ext) => fname.endsWith(ext))) {
                    this.notification.add(
                        _t("Invalid file format: '%(name)s'. Only %(exts)s files are allowed.", {
                            name: file.name,
                            exts: allowedExts.join(", "),
                        }),
                        { type: "danger", sticky: true }
                    );
                    ev.target.value = null;
                    return null;
                }
            }
        }
        return super.onFileChange(...arguments);
    }
}

export class LimitedBinaryField extends BinaryField {
    static template = "bunna_succession_management.LimitedBinaryField";
    static components = {
        ...BinaryField.components,
        FileUploader: LimitedFileUploader,
    };
    static props = {
        ...BinaryField.props,
        maxFileSize: { type: Number, optional: true },
    };

    update(info) {
        const maxBytes = this.props.maxFileSize || DEFAULT_MAX_FILE_SIZE;
        if (info && !checkMaxFileSize(info.name, info.size, maxBytes, this.notification)) {
            return;
        }
        return super.update(...arguments);
    }
}

export const limitedBinaryField = {
    ...binaryField,
    component: LimitedBinaryField,
    displayName: _t("File (Max Size Limited)"),
    supportedOptions: [
        ...binaryField.supportedOptions,
        {
            label: _t("Max file size (bytes)"),
            name: "max_file_size",
            type: "number",
        },
    ],
    extractProps: (fieldInfo) => ({
        ...binaryField.extractProps(fieldInfo),
        maxFileSize: fieldInfo.options?.max_file_size,
    }),
};

registry.category("fields").add("limited_binary", limitedBinaryField);
