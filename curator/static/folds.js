// A search on This week opens the folded lists, so a match in one can be seen, and folds them again
// as they were once the search is cleared. Runs after app.js, which fills the box from the address.
const box = document.querySelector("[data-find] input[type=search]");
const folds = [...document.querySelectorAll("[data-find-group] > details")];
let before = null; // which were open when the search began
function follow() {
  const searching = box.value.trim() !== "";
  if (searching && !before) {
    before = folds.map((fold) => fold.open);
    folds.forEach((fold) => {
      fold.open = true;
    });
  } else if (!searching && before) {
    folds.forEach((fold, i) => {
      fold.open = before[i];
    });
    before = null;
  }
}
if (box) {
  box.addEventListener("input", follow);
  follow();
}
