/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { ContactImageField } from "@web/views/fields/contact_image/contact_image_field";
import { fileTypeMagicWordMap } from "@web/views/fields/image/image_field";
import { isBinarySize } from "@web/core/utils/binary";
import { imageUrl } from "@web/core/utils/urls";

/**
 * Patch ContactImageField to support dynamic MIME types (SVG, WebP, JPG, PNG)
 * instead of hardcoding "image/png" for fallback avatars.
 */
patch(ContactImageField.prototype, {
    getUrl(imageFieldName) {
        if (
            this.props.previewImage &&
            (!this.props.record.data[this.props.name] || !this.state.isValid)
        ) {
            if (isBinarySize(this.props.record.data[imageFieldName])) {
                this.lastURL = imageUrl(
                    this.props.record.resModel,
                    this.props.record.resId,
                    imageFieldName,
                    { unique: this.rawCacheKey }
                );
            } else {
                const rawData = this.props.record.data[imageFieldName];
                const magic = fileTypeMagicWordMap[rawData?.[0]] || "png";
                this.lastURL = `data:image/${magic};base64,${rawData}`;
            }
            return this.lastURL;
        }
        return super.getUrl(...arguments);
    },
});
