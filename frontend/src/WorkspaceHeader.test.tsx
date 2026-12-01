import { createRef } from "react";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { WorkspaceHeader } from "./WorkspaceHeader";

it("separa el tema y el idioma en dos menús del encabezado", async () => {
  const onTheme = vi.fn(), onLanguage = vi.fn();
  const user = userEvent.setup();
  render(<WorkspaceHeader title="Auditoría" icon="audit" token="t" roleLabel="Auditor" language="es" theme="dark"
    user={{ id: "1", username: "auditor", role: "auditor", active: 1 }} signingOut={false} activeModule="audit" noticeVersion={0}
    onLanguage={onLanguage} onTheme={onTheme} onProfile={vi.fn()} onLogout={vi.fn()} onNotifications={vi.fn()} onMenu={vi.fn()}
    menuOpen={false} menuButtonRef={createRef()} />);

  await user.click(screen.getByRole("button", { name: "Cambiar tema" }));
  expect(screen.getByRole("radiogroup", { name: "Tema" })).toBeTruthy();
  expect(screen.queryByRole("radiogroup", { name: "Idioma" })).toBeNull();
  await user.click(screen.getByRole("radio", { name: "Claro" }));
  expect(onTheme).toHaveBeenCalledWith("light");

  await user.click(screen.getByRole("button", { name: "Cambiar idioma" }));
  expect(screen.getByRole("radiogroup", { name: "Idioma" })).toBeTruthy();
  expect(screen.queryByRole("radiogroup", { name: "Tema" })).toBeNull();
  await user.click(screen.getByRole("radio", { name: "English" }));
  expect(onLanguage).toHaveBeenCalledWith("en");
});
