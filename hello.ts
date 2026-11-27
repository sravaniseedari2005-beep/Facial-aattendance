import { GetObjectCommand, S3Client } from "@aws-sdk/client-s3";
import { createRealtime, rawSql } from "@neon/realtime/server";

const s3 = new S3Client({ forcePathStyle: true });
const query = rawSql("SELECT day, kind, label FROM public.training_calendar ORDER BY day");
const publicHeaders = { "Access-Control-Allow-Origin": "*", "X-Content-Type-Options": "nosniff" };
let realtime: ReturnType<typeof connectRealtime> | undefined;

function connectRealtime() {
  return createRealtime({
    url: process.env.AAROHAN_REALTIME_URL!,
    secret: process.env.AAROHAN_REALTIME_SECRET!,
    db: decodeURIComponent(new URL(process.env.DATABASE_URL!).pathname.slice(1)),
  });
}

async function calendarEvents(request: Request) {
  realtime ??= connectRealtime();
  const subscription = await realtime.subscribe(query);
  if (request.signal.aborted) {
    subscription.unsubscribe();
    return new Response(null, { status: 204, headers: publicHeaders });
  }
  const encoder = new TextEncoder();
  let cleanup = () => subscription.unsubscribe();
  const body = new ReadableStream({
    start(controller) {
      const send = (message: string) => controller.enqueue(encoder.encode(message));
      let closed = false;
      const heartbeat = setInterval(() => send(": ping\n\n"), 15_000);
      const unsubscribeUpdate = subscription.onUpdate(update => {
        if (update.type === "changes" || update.type === "rows") send("event: calendar\ndata: updated\n\n");
      });
      const unsubscribeState = subscription.onStateChange(state => {
        if (state.status === "error") finish();
      });
      function finish() {
        cleanup();
        controller.close();
      }
      cleanup = () => {
        if (closed) return;
        closed = true;
        clearInterval(heartbeat);
        request.signal.removeEventListener("abort", finish);
        unsubscribeUpdate();
        unsubscribeState();
        subscription.unsubscribe();
      };
      request.signal.addEventListener("abort", finish, { once: true });
      send(": connected\n\n");
      if (subscription.getState().status === "error") finish();
    },
    cancel() {
      cleanup();
    },
  });
  return new Response(body, {
    headers: { ...publicHeaders, "Content-Type": "text/event-stream", "Cache-Control": "no-cache, no-transform" },
  });
}

export default {
  async fetch(request: Request) {
    if (request.method !== "GET") return new Response(null, { status: 405 });
    const path = new URL(request.url).pathname;
    try {
      if (path === "/logo.png") {
        const object = await s3.send(new GetObjectCommand({ Bucket: "assets", Key: "aarohan-logo.png" }));
        if (!object.Body) return new Response(null, { status: 404, headers: publicHeaders });
        return new Response(object.Body.transformToWebStream() as ReadableStream, {
          headers: { ...publicHeaders, "Content-Type": "image/png", "Cache-Control": "public, max-age=3600" },
        });
      }
      if (path === "/calendar-events") return await calendarEvents(request);
      if (path === "/health") return Response.json({ status: "ok" }, { headers: publicHeaders });
      return new Response(null, { status: 404, headers: publicHeaders });
    } catch (error) {
      console.error("Aarohan service request failed", path, error instanceof Error ? error.name : "UnknownError");
      return new Response(null, { status: 503, headers: publicHeaders });
    }
  },
};
