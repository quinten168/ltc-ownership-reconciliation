// Show the server's confirmation step as a pop-up. Without JavaScript it is a normal page.
const dialog = document.getElementById("confirm");

document.querySelectorAll("form[data-confirm]").forEach((form) => {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    let step = null;
    try {
      const response = await fetch(form.action, { method: "POST", body: new FormData(form) });
      const page = new DOMParser().parseFromString(await response.text(), "text/html");
      step = page.querySelector("[data-dialog]");
    } catch (error) { /* fall through to a normal submit */ }
    if (!step) { form.submit(); return; }  // an error: let the page show it
    dialog.replaceChildren(document.importNode(step, true));
    dialog.querySelector("[data-cancel]").addEventListener("click", (e) => { e.preventDefault(); dialog.close(); });
    // The write happens during this request; show that and block a second click.
    const confirmForm = dialog.querySelector("form");
    confirmForm.addEventListener("submit", () => {
      const button = confirmForm.querySelector("button");
      button.disabled = true;
      button.textContent = "Working…";
    });
    dialog.showModal();
  });
});
