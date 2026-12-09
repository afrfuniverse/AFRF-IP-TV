const selectAll = document.getElementById("select-all");
if (selectAll) {
  selectAll.addEventListener("change", () => {
    document.querySelectorAll(".row-check").forEach(cb => cb.checked = selectAll.checked);
  });
}
