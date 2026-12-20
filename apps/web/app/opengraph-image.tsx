import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { ImageResponse } from "next/og";

export const alt = "PaperLoom — Your research assistant";
export const size = { width: 1200, height: 630 };
export const contentType = "image/png";

const fraunces = readFile(join(process.cwd(), "assets/fonts/Fraunces-SemiBold.woff"));
const outfit = readFile(join(process.cwd(), "assets/fonts/Outfit-Medium.woff"));

export default async function OpenGraphImage() {
  const [frauncesData, outfitData] = await Promise.all([fraunces, outfit]);

  return new ImageResponse(
    (
      <div
        style={{
          width: "100%",
          height: "100%",
          display: "flex",
          background: "#e7e1d4",
          padding: 48,
        }}
      >
        <div
          style={{
            width: "100%",
            height: "100%",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            background: "#f6f1e7",
            border: "2px solid #d9d0c0",
            borderRadius: 36,
            padding: "0 72px",
          }}
        >
          <svg width="196" height="196" viewBox="0 0 64 64">
            <rect width="64" height="64" rx="8" fill="#0e1621" />
            <circle cx="32" cy="13.4" r="2.15" fill="#c1a05d" />
            <path
              d="M11.8 47.9 L30.1 19.5 L32 21.6 L33.9 19.5 L52.2 47.9 L43.6 47.9 L32 26.6 L20.4 47.9 Z"
              fill="#fefefe"
            />
            <path
              d="M24.2 35.6h15.6M24.2 39.4h15.6M24.2 43.2h9.4"
              stroke="#f6f1e7"
              strokeWidth="1.45"
              strokeLinecap="round"
            />
            <rect x="19" y="53.3" width="26" height="0.85" fill="#c1a05d" />
          </svg>
          <div
            style={{
              display: "flex",
              flexDirection: "column",
              marginLeft: 52,
            }}
          >
            <div
              style={{
                fontFamily: "Fraunces",
                fontSize: 92,
                lineHeight: 1,
                color: "#1c1915",
                letterSpacing: -1.5,
              }}
            >
              PaperLoom
            </div>
            <div
              style={{
                marginTop: 22,
                fontFamily: "Outfit",
                fontSize: 40,
                lineHeight: 1.2,
                color: "#0e1621",
              }}
            >
              Your research assistant
            </div>
          </div>
        </div>
      </div>
    ),
    {
      ...size,
      fonts: [
        { name: "Fraunces", data: frauncesData, style: "normal", weight: 600 },
        { name: "Outfit", data: outfitData, style: "normal", weight: 500 },
      ],
    },
  );
}
