import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { t } from "../i18n";
import UploadPanel from "./UploadPanel";

const MB = 1024 * 1024;

describe("UploadPanel", () => {
  afterEach(cleanup);

  it("shows how much of the study is sent", () => {
    render(<UploadPanel progress={{ loaded: 45 * MB, total: 180 * MB }} />);
    expect(screen.getByRole("progressbar").getAttribute("aria-valuenow")).toBe("25");
    screen.getByText("25%");
    screen.getByText(t("studies.upload.sent", { loaded: "45", total: "180" }));
  });

  it("says the server is storing the study once every byte is sent", () => {
    render(<UploadPanel progress={{ loaded: 180 * MB, total: 180 * MB }} />);
    expect(screen.getByRole("progressbar").getAttribute("aria-valuenow")).toBe("100");
    screen.getByText(t("studies.upload.server"));
  });

  it("waits for the first progress event while the files are prepared", () => {
    render(<UploadPanel progress={null} />);
    expect(screen.getByRole("progressbar").getAttribute("aria-valuenow")).toBe("0");
    screen.getByText(t("studies.upload.preparing"));
  });
});
