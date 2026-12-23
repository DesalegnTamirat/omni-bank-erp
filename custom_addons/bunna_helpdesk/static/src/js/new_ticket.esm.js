import {_t} from "@web/core/l10n/translation";
import {humanNumber} from "@web/core/utils/numbers";
import publicWidget from "@web/legacy/js/public/public_widget";

function createSvgIcon(pathD, color) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("fill", "none");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("width", "16");
    svg.setAttribute("height", "16");
    if (color) {
        svg.style.color = color;
    }
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("stroke-linecap", "round");
    path.setAttribute("stroke-linejoin", "round");
    path.setAttribute("stroke-width", "2");
    path.setAttribute("d", pathD);
    svg.appendChild(path);
    return svg;
}

publicWidget.registry.NewTicket = publicWidget.Widget.extend({
    selector: "form[action='/submitted/ticket']",
    events: {
        'change input[name="attachment"]': "_onChangeAttachment",
        "click #ea_upload_zone": "_onClickUploadZone",
        "dragenter #ea_upload_zone": "_onDragOverUploadZone",
        "dragover #ea_upload_zone": "_onDragOverUploadZone",
        "dragleave #ea_upload_zone": "_onDragLeaveUploadZone",
        "drop #ea_upload_zone": "_onDropUploadZone",
        "click .ea-file-remove": "_onClickRemoveFile",
        submit: "_onSubmitForm",
    },

    _filterAndSyncFiles(files) {
        const attachmentInput = this.el.querySelector("#attachment");
        const informationInput = this.el.querySelector("#attachment_information");
        if (!attachmentInput) {
            return;
        }
        if (informationInput) {
            informationInput.style.display = "none";
        }
        const maxUploadSize = parseInt(
            attachmentInput.getAttribute("max_upload_size"),
            10
        );
        const dt = new DataTransfer();
        for (const file of files || []) {
            if (!Number.isNaN(maxUploadSize) && maxUploadSize > 0 && file.size > maxUploadSize) {
                if (informationInput) {
                    informationInput.textContent = _t(
                        "The selected file (%sB) is over the maximum allowed file size (%sB).",
                        humanNumber(file.size),
                        humanNumber(maxUploadSize)
                    );
                    informationInput.style.display = "";
                }
            } else {
                dt.items.add(file);
            }
        }
        attachmentInput.files = dt.files;
        this._renderFileList();
    },

    _renderFileList() {
        const attachmentInput = this.el.querySelector("#attachment");
        const fileList = this.el.querySelector("#ea_file_list");
        if (!attachmentInput || !fileList) {
            return;
        }
        fileList.replaceChildren();
        const files = attachmentInput.files;
        if (!files || files.length === 0) {
            return;
        }

        Array.from(files).forEach((file, index) => {
            const sizeKB = (file.size / 1024).toFixed(1);
            const sizeStr =
                sizeKB > 1024 ? `${(sizeKB / 1024).toFixed(1)} MB` : `${sizeKB} KB`;

            const item = document.createElement("div");
            item.className = "ea-file-item";

            const nameWrap = document.createElement("div");
            nameWrap.className = "ea-file-name";
            nameWrap.appendChild(
                createSvgIcon(
                    "M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z",
                    "#64748b"
                )
            );

            const labelSpan = document.createElement("span");
            labelSpan.textContent = `${file.name} `;
            const sizeSpan = document.createElement("span");
            sizeSpan.style.color = "#94a3b8";
            sizeSpan.style.fontWeight = "400";
            sizeSpan.style.fontSize = "12px";
            sizeSpan.textContent = `(${sizeStr})`;
            labelSpan.appendChild(sizeSpan);
            nameWrap.appendChild(labelSpan);

            const removeBtn = document.createElement("button");
            removeBtn.type = "button";
            removeBtn.className = "ea-file-remove";
            removeBtn.setAttribute("data-index", String(index));
            removeBtn.appendChild(createSvgIcon("M6 18L18 6M6 6l12 12"));

            item.appendChild(nameWrap);
            item.appendChild(removeBtn);
            fileList.appendChild(item);
        });
    },

    _onClickUploadZone(ev) {
        if (ev.target && ev.target.id === "attachment") {
            return;
        }
        const fileInput = this.el.querySelector("#attachment");
        if (fileInput) {
            fileInput.click();
        }
    },

    _onDragOverUploadZone(ev) {
        ev.preventDefault();
        const uploadZone = ev.currentTarget;
        uploadZone.style.borderColor = "#c17540";
        uploadZone.style.backgroundColor = "#fdfaf7";
    },

    _onDragLeaveUploadZone(ev) {
        ev.preventDefault();
        const uploadZone = ev.currentTarget;
        uploadZone.style.borderColor = "#cbd5e1";
        uploadZone.style.backgroundColor = "#f8fafc";
    },

    _onDropUploadZone(ev) {
        ev.preventDefault();
        const uploadZone = ev.currentTarget;
        uploadZone.style.borderColor = "#cbd5e1";
        uploadZone.style.backgroundColor = "#f8fafc";
        const files = ev.originalEvent?.dataTransfer?.files || ev.dataTransfer?.files;
        if (files) {
            this._filterAndSyncFiles(files);
        }
    },

    _onChangeAttachment(ev) {
        ev.preventDefault();
        const attachmentInput = this.el.querySelector("#attachment");
        if (attachmentInput) {
            this._filterAndSyncFiles(attachmentInput.files);
        }
    },

    _onClickRemoveFile(ev) {
        ev.stopPropagation();
        const btn = ev.currentTarget;
        const idx = parseInt(btn.getAttribute("data-index"), 10);
        const fileInput = this.el.querySelector("#attachment");
        if (!fileInput || Number.isNaN(idx)) {
            return;
        }
        const dt = new DataTransfer();
        const files = fileInput.files;
        for (let i = 0; i < files.length; i++) {
            if (i !== idx) {
                dt.items.add(files[i]);
            }
        }
        fileInput.files = dt.files;
        this._renderFileList();
    },

    _onSubmitForm() {
        const submitBtn = this.el.querySelector("#ea_submit_btn");
        if (submitBtn) {
            submitBtn.disabled = true;
            const span = submitBtn.querySelector("span");
            if (span) {
                span.textContent = _t("Submitting...");
            }
        }
    },
});
