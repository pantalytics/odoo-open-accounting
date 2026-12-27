// Copyright 2026 Pantalytics B.V.
// License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import { registry } from "@web/core/registry";
import { formView } from "@web/views/form/form_view";

const { Controller } = formView;

// A report has nothing to save, but the buttons on its rows need rows that are saved.
class RevaluationController extends Controller {
    get modelParams() {
        const params = super.modelParams;
        params.hooks.onRecordChanged = () => {
            // Not awaited: the change itself has to be done first.
            Promise.resolve().then(() => this.model.root.save({ onError: () => {} }));
        };
        return params;
    }
}

registry.category("views").add("pan_revaluation_form", {
    ...formView,
    Controller: RevaluationController,
});
