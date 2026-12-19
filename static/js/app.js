/* Vita CRM
   Tabler bundles Bootstrap 5 and listens on document for data-bs-toggle
   (collapse, dropdown, modal, alert, tab). HTML inserted by HTMX keeps
   working through those listeners.

   Tooltips and popovers are not delegated. Create each instance once,
   including after htmx:afterSwap. Do not rebind listeners here.

   The Mostrar select submits its own form, so the list reloads at the
   new page size without a second button. The Estado select on
   Seguimiento does the same.

   Marcar contactada and Quitar contacto open a confirmation modal.
   Confirmar submits the row form; Cancelar leaves the list unchanged.
*/
(function () {
  "use strict";

  function bootstrapApi() {
    if (!window.tabler || !window.tabler.bootstrap) {
      return null;
    }
    return window.tabler.bootstrap;
  }

  function initWidgets(root) {
    var api = bootstrapApi();
    if (!api || !root || typeof root.querySelectorAll !== "function") {
      return;
    }

    var nodes = [];
    if (typeof root.matches === "function" && root.matches("[data-bs-toggle='tooltip'], [data-bs-toggle='popover']")) {
      nodes.push(root);
    }
    root.querySelectorAll("[data-bs-toggle='tooltip'], [data-bs-toggle='popover']").forEach(function (node) {
      nodes.push(node);
    });

    nodes.forEach(function (node) {
      var Widget = node.getAttribute("data-bs-toggle") === "popover" ? api.Popover : api.Tooltip;
      if (!Widget.getInstance(node)) {
        new Widget(node);
      }
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () {
      initWidgets(document);
    });
  } else {
    initWidgets(document);
  }

  document.addEventListener("change", function (event) {
    var select = event.target;
    if (!select || !select.form) {
      return;
    }
    var name = select.getAttribute("name");
    var label = select.form.getAttribute("aria-label");
    if (name === "page_size" && label === "Mostrar") {
      select.form.submit();
    }
    if (name === "estado" && label === "Estado") {
      select.form.submit();
    }
  });

  document.addEventListener("htmx:afterSwap", function (event) {
    var detail = event.detail || {};
    initWidgets(detail.target || event.target);
  });

  function blurIfInside(modalEl) {
    var active = document.activeElement;
    if (active && modalEl.contains(active) && typeof active.blur === "function") {
      active.blur();
    }
  }

  function hideNewClientModal(modalEl, modal) {
    modalEl.addEventListener(
      "hidden.bs.modal",
      function () {
        var body = document.getElementById("new-client-modal-body");
        if (body) {
          body.replaceChildren();
        }
      },
      { once: true }
    );
    modal.hide();
    // The focus trap turns off as hide() starts. Blurring earlier snaps
    // focus back into the form and the dialog stays open.
    blurIfInside(modalEl);
  }

  document.addEventListener("closeNewClientModal", function () {
    var modalEl = document.getElementById("new-client-modal");
    var api = bootstrapApi();
    if (!modalEl || !api || !api.Modal) {
      return;
    }
    var modal = api.Modal.getInstance(modalEl);
    if (!modal) {
      return;
    }
    // HTMX is still inside afterSettle when this event fires. Closing on
    // the next turn runs after that settle releases focus.
    window.setTimeout(function () {
      if (!modal._isTransitioning) {
        hideNewClientModal(modalEl, modal);
        return;
      }
      function afterTransition() {
        modalEl.removeEventListener("shown.bs.modal", afterTransition);
        modalEl.removeEventListener("hidden.bs.modal", afterTransition);
        if (modal._isShown) {
          hideNewClientModal(modalEl, modal);
        }
      }
      modalEl.addEventListener("shown.bs.modal", afterTransition);
      modalEl.addEventListener("hidden.bs.modal", afterTransition);
    }, 0);
  });

  var pendingSeguimientoForm = null;
  var pendingSeguimientoTrigger = null;

  function fillSeguimientoModal(trigger) {
    if (!trigger) {
      return;
    }
    var title = document.getElementById("seguimiento-confirm-modal-title");
    var message = document.getElementById("seguimiento-confirm-modal-message");
    var formId = trigger.getAttribute("data-confirm-form");
    pendingSeguimientoForm = formId ? document.getElementById(formId) : null;
    if (title) {
      title.textContent = trigger.getAttribute("data-confirm-title") || title.textContent;
    }
    if (message) {
      message.textContent = trigger.getAttribute("data-confirm-message") || message.textContent;
    }
  }

  document.addEventListener("click", function (event) {
    var trigger = event.target.closest("[data-confirm-form]");
    if (!trigger) {
      return;
    }
    pendingSeguimientoTrigger = trigger;
    fillSeguimientoModal(trigger);
  });

  document.addEventListener("show.bs.modal", function (event) {
    var modalEl = event.target;
    if (!modalEl || modalEl.id !== "seguimiento-confirm-modal") {
      return;
    }
    var related = event.relatedTarget;
    var trigger = pendingSeguimientoTrigger;
    if (!trigger && related && typeof related.closest === "function") {
      trigger = related.closest("[data-confirm-form]");
    }
    fillSeguimientoModal(trigger);
  });

  document.addEventListener("hidden.bs.modal", function (event) {
    if (event.target && event.target.id === "seguimiento-confirm-modal") {
      pendingSeguimientoForm = null;
    }
  });

  document.addEventListener("click", function (event) {
    var button = event.target.closest("[data-confirm-submit]");
    if (!button || !pendingSeguimientoForm) {
      return;
    }
    button.disabled = true;
    pendingSeguimientoForm.submit();
  });
})();
