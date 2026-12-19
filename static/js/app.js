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

   Client phone inputs marked with data-phone-digits accept only digits,
   up to ten characters.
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
    return String(value || "").replace(/\D/g, "").slice(0, 10);
  }

  function phoneSelection(input) {
    var start = typeof input.selectionStart === "number" ? input.selectionStart : input.value.length;
    var end = typeof input.selectionEnd === "number" ? input.selectionEnd : input.value.length;
    return { start: start, end: end };
  }

  function setPhoneValue(input, value, cursor) {
    input.value = value;
    if (typeof input.setSelectionRange === "function") {
      input.setSelectionRange(cursor, cursor);
    }
  }

  function insertPhoneDigits(input, text) {
    var selection = phoneSelection(input);
    var next = phoneDigitsOnly(
      input.value.slice(0, selection.start) + String(text || "") + input.value.slice(selection.end)
    );
    var cursor = phoneDigitsOnly(input.value.slice(0, selection.start) + String(text || "")).length;
    setPhoneValue(input, next, Math.min(cursor, next.length));
  }

  function sanitizePhoneInput(input) {
    var start = input.selectionStart;
    var before = input.value;
    var next = phoneDigitsOnly(before);
    if (next === before) {
      return;
    }
    var cursor = next.length;
    if (typeof start === "number") {
      cursor = Math.min(before.slice(0, start).replace(/\D/g, "").length, next.length);
    }
    setPhoneValue(input, next, cursor);
  }

  function bindPhoneDigits(input) {
    if (!input || input.getAttribute("data-phone-digits-bound") === "true") {
      return;
    }
    input.setAttribute("data-phone-digits-bound", "true");

    input.addEventListener("keydown", function (event) {
      if (event.ctrlKey || event.metaKey || event.altKey) {
        return;
      }
      if (!event.key || event.key.length !== 1) {
        return;
      }
      if (!/^\d$/.test(event.key)) {
        event.preventDefault();
      }
    });

    input.addEventListener("beforeinput", function (event) {
      var type = event.inputType || "";
      if (type.indexOf("delete") === 0 || type === "historyUndo" || type === "historyRedo") {
        return;
      }
      if (type === "insertFromPaste" || type === "insertFromDrop") {
        return;
      }
      if (event.data != null && !/^\d+$/.test(event.data)) {
        event.preventDefault();
      }
    });

    input.addEventListener("paste", function (event) {
      event.preventDefault();
      var clipboard = event.clipboardData || window.clipboardData;
      insertPhoneDigits(input, clipboard ? clipboard.getData("text") : "");
    });

    input.addEventListener("drop", function (event) {
      event.preventDefault();
      var transfer = event.dataTransfer;
      insertPhoneDigits(input, transfer ? transfer.getData("text") : "");
    });

    input.addEventListener("input", function () {
      sanitizePhoneInput(input);
    });
  }

  function initPhoneDigits(root) {
    if (!root || typeof root.querySelectorAll !== "function") {
      return;
    }
    var nodes = [];
    if (typeof root.matches === "function" && root.matches("[data-phone-digits]")) {
      nodes.push(root);
    }
    root.querySelectorAll("[data-phone-digits]").forEach(function (node) {
      nodes.push(node);
    });
    nodes.forEach(bindPhoneDigits);
  }

  function initWidgets(root) {
    initPhoneDigits(root);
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
