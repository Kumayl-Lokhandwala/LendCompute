import { Cta } from "@/components/site/cta";
import { Faq } from "@/components/site/faq";
import { Features } from "@/components/site/features";
import { Footer } from "@/components/site/footer";
import { GetStarted } from "@/components/site/get-started";
import { Hero } from "@/components/site/hero";
import { HowItWorks } from "@/components/site/how-it-works";
import { Navbar } from "@/components/site/navbar";
import { Problem } from "@/components/site/problem";
import { RealRun } from "@/components/site/real-run";
import { Security } from "@/components/site/security";
import { UseCases } from "@/components/site/use-cases";
import { WorksWith } from "@/components/site/works-with";

export default function Home() {
  return (
    <>
      <Navbar />
      <main>
        <Hero />
        <WorksWith />
        <Problem />
        <HowItWorks />
        <Features />
        <RealRun />
        <UseCases />
        <Security />
        <GetStarted />
        <Faq />
        <Cta />
      </main>
      <Footer />
    </>
  );
}
