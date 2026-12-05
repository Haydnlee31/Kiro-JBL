import { StaffCallDemo } from "@/components/nurse/call/StaffCallDemo";

export const metadata = { title: "Staff call · design demo" };

// A scripted staff call (synthetic data), for trying the call screen and its side panels without a patient.
export default function StaffCallDemoPage() {
  return <StaffCallDemo />;
}
