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

   Client phone inputs marked with data-phone-mask show (09XX) XXX-XXX
   while typing. The server stores the ten digits.
*/
(function () {
  "use strict";

  function bootstrapApi() {
    if (!window.tabler || !window.tabler.bootstrap) {
      return null;
    }
    return window.tabler.bootstrap;
  }

  function phoneDigitsOnly(value) {
    return String(value || "").replace(/\D/g, "");
  }

  function localPhoneDigits(value) {
    var digits = phoneDigitsOnly(value);
    if (digits.indexOf("595") === 0) {
      digits = digits.slice(3);
      if (digits.charAt(0) !== "0") {
        digits = "0" + digits;
      }
    }
    if (!digits) {
      return "";
    }
    if (digits.indexOf("09") !== 0) {
      if (digits.charAt(0) === "0") {
        digits = "09" + digits.slice(1);
      } else if (digits.charAt(0) === "9") {
        digits = "0" + digits;
      } else {
        digits = "09" + digits;
      }
    }
    return digits.slice(0, 10);
  }

  function formatPhoneMask(value) {
    var digits = localPhoneDigits(value);
    if (!digits) {
      return "";
    }
    var shown = "(" + digits.slice(0, Math.min(4, digits.length));
    if (digits.length < 4) {
      return shown;
    }
    shown += ")";
    if (digits.length === 4) {
      return shown;
    }
    shown += " " + digits.slice(4, Math.min(7, digits.length));
    if (digits.length <= 7) {
      return shown;
    }
    return shown + "-" + digits.slice(7);
  }

  function canPrefillPhoneMask(value) {
    var digits = phoneDigitsOnly(value);
    return (
      /^09\d{8}$/.test(digits) ||
      /^9\d{8}$/.test(digits) ||
      /^5959\d{8}$/.test(digits)
    );
  }

  function bindPhoneMask(input) {
    if (!input || input.getAttribute("data-phone-mask-bound") === "true") {
      return;
    }
    input.setAttribute("data-phone-mask-bound", "true");
    if (input.value && canPrefillPhoneMask(input.value)) {
      input.value = formatPhoneMask(input.value);
    }
    input.addEventListener("input", function () {
      input.value = formatPhoneMask(input.value);
    });
  }

  function initPhoneMasks(root) {
    if (!root || typeof root.querySelectorAll !== "function") {
      return;
    }
    var nodes = [];
    if (typeof root.matches === "function" && root.matches("[data-phone-mask]")) {
      nodes.push(root);
    }
    root.querySelectorAll("[data-phone-mask]").forEach(function (node) {
      nodes.push(node);
    });
    nodes.forEach(bindPhoneMask);
  }

  function initWidgets(root) {
    initPhoneMasks(root);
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
