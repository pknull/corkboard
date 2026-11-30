import { host } from "/_host/client.js";

const tally = document.querySelector("#tally");
const mine = document.querySelector("#mine");

host.onState((state) => {
  const answers = state.records.answers;
  const fields = state.app.collections.answers.fields;

  tally.replaceChildren(...["fri", "sat", "sun"].map((night) => {
    const yes = answers.filter((answer) => answer.data[night]);
    const names = yes.map((answer) => answer.owner_name || "someone").join(", ");
    return host.node("li", `${fields[night].label}: ${yes.length}${names ? ` (${names})` : ""}`);
  }));

  if (!state.me) {
    mine.replaceChildren(host.signInPrompt());
    return;
  }
  const own = answers.find((answer) => answer.mine);
  const parts = [host.node("h2", `Your answer, ${state.me.name}`), host.form("answers", { record: own })];
  if (own) parts.push(host.removeButton("answers", own, "Withdraw my answer"));
  parts.push(host.signOutButton());
  mine.replaceChildren(...parts);
});
