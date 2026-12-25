(function () {
  function fieldFor(button) {
    var id = button.getAttribute("data-copy-target");
    return id ? document.getElementById(id) : null;
  }

  function promptText(field) {
    if (!field) return "";
    if (typeof field.value === "string") return field.value;
    return field.textContent || "";
  }

  function setCopied(button, copied) {
    var label = button.querySelector(".copy-label");
    if (copied) {
      button.setAttribute("data-copied", "true");
      if (label) label.textContent = "Copied";
      button.setAttribute("aria-label", button.getAttribute("data-copied-label") || "Copied");
    } else {
      button.removeAttribute("data-copied");
      if (label) label.textContent = "Copy";
      button.setAttribute("aria-label", button.getAttribute("data-copy-label") || "Copy");
    }
  }

  function fallbackCopy(field) {
    if (!field) return;
    field.focus();
    if (typeof field.select === "function") field.select();
  }

  function copyFrom(button) {
    var field = fieldFor(button);
    var text = promptText(field);
    if (!text) {
      fallbackCopy(field);
      return;
    }
    var write = navigator.clipboard && navigator.clipboard.writeText
      ? navigator.clipboard.writeText(text)
      : Promise.reject();
    write.then(function () {
      setCopied(button, true);
      window.setTimeout(function () {
        setCopied(button, false);
      }, 2000);
    }).catch(function () {
      fallbackCopy(field);
    });
  }

  document.addEventListener("click", function (event) {
    var target = event.target;
    if (!target || typeof target.closest !== "function") return;
    var button = target.closest("[data-copy-target]");
    if (!button) return;
    event.preventDefault();
    copyFrom(button);
  });
})();
