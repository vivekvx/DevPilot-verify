import { SiteChrome } from "@/components/site-chrome";

export default function HomePage() {
  return (
    <SiteChrome>
      <section className="mx-auto w-full max-w-[760px] px-6 py-24">
        <span className="eyebrow">Under construction</span>
        <h1 className="display mt-5 text-[clamp(2.1rem,4vw,3.2rem)]">
          Agentrail is pivoting.
        </h1>
        <p className="mt-4 max-w-lg text-[16px] leading-7 text-[var(--body)]">
          This app is being rebuilt as a verification gate for AI-generated
          code patches. See PLAN.md at the repo root for the build phases.
        </p>
      </section>
    </SiteChrome>
  );
}
