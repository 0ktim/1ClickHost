const button = document.querySelector("#hello");
const status = document.querySelector("#status");
button.addEventListener("click", () => {
  status.textContent = "Hello from your website!";
  button.textContent = "Nice to meet you";
  button.disabled = true;
});
