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
          <svg width="196" height="196" viewBox="0 0 32 32">
            <rect width="32" height="32" rx="8" fill="#1d5c4d" />
            <path
              d="M8 10h16M8 16h16M8 22h9"
              stroke="#f6f1e7"
              strokeWidth="1.7"
              strokeLinecap="round"
            />
            <circle cx="23.2" cy="22" r="2.1" fill="#e7b6a6" />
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
                color: "#1d5c4d",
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
