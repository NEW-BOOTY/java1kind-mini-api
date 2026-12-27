// Copyright © 2026 Devin B. Royal. All Rights Reserved.
// Single config point: change this one address if the owner wants purchase requests sent elsewhere.
const CONTACT_EMAIL = "Java1kind@programmer.net";

document.querySelectorAll("[data-filter]").forEach(function (btn) {
  btn.addEventListener("click", function () {
    document.querySelectorAll("[data-filter]").forEach(function (b) { b.classList.remove("active"); });
    btn.classList.add("active");
    var tier = btn.getAttribute("data-filter");
    document.querySelectorAll("#catalog-grid .card").forEach(function (card) {
      card.style.display = (tier === "all" || card.getAttribute("data-tier") === tier) ? "" : "none";
    });
  });
});

(function () {
  var params = new URLSearchParams(window.location.search);
  var sel = document.getElementById("product-select");
  if (sel && params.get("product")) sel.value = params.get("product");
  var form = document.getElementById("purchase-form");
  if (!form) return;
  form.addEventListener("submit", function (e) {
    e.preventDefault();
    var d = new FormData(form);
    var productSel = form.querySelector('[name="product"]');
    var productText = productSel && productSel.selectedIndex > 0 ? productSel.options[productSel.selectedIndex].text : (d.get("product") || "");
    var subject = "MINI-API purchase request — " + productText + " (" + d.get("tier") + ")";
    var body = "Name: " + d.get("name") + "\nEmail: " + d.get("email") + "\nProduct: " + productText +
      "\nLicense tier: " + d.get("tier") + "\n\nMessage:\n" + (d.get("message") || "");
    window.location.href = "mailto:" + CONTACT_EMAIL + "?subject=" + encodeURIComponent(subject) + "&body=" + encodeURIComponent(body);
  });
})();
// Copyright © 2026 Devin B. Royal. All Rights Reserved.
