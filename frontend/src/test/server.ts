import { http, HttpResponse, type JsonBodyType } from "msw";
import { setupServer } from "msw/node";

import profile from "./fixtures/profile.json";

// the backend as the tests see it, with a live session; each test adds the endpoints it needs with server.use()
export const server = setupServer(
  http.get("/api/health", () => HttpResponse.json({ orthanc: "ok" })),
  http.get("/api/profile/", () => HttpResponse.json(profile)),
);

// what Django answers without a session cookie
export const noSession = () => HttpResponse.json({ detail: "Authentication credentials were not provided." }, { status: 403 });

export interface Sent {
  path: string;
  csrf: string | null;
  body: unknown;
}

// POSTs that reached the backend under these paths, in the order they came
export function capturePosts(...paths: string[]): Sent[] {
  const sent: Sent[] = [];
  server.use(
    ...paths.map((path) =>
      http.post(path, async ({ request }) => {
        const text = await request.text();
        let body: unknown = null;
        try {
          body = text ? JSON.parse(text) : null;
        } catch {
          // jsdom's FormData reaches MSW only as "[object FormData]"; tests read it from api.post instead
          body = text;
        }
        sent.push({ path: new URL(request.url).pathname, csrf: request.headers.get("X-CSRFToken"), body });
        return new HttpResponse(null, { status: 204 });
      }),
    ),
  );
  return sent;
}

export { http, HttpResponse, type JsonBodyType };
