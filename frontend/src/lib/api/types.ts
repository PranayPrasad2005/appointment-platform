/** Short names for the generated API types (schema.d.ts, from the backend's OpenAPI). */
import type { components, paths } from "./schema";

export type { paths };
export type Schemas = components["schemas"];
export type Session = Schemas["SessionOut"];
export type TenantChoice = Schemas["TenantOut"];
export type Me = Schemas["MeOut"];
export type BookingSettings = Schemas["BookingSettingsOut"];
export type BookingSettingsPatch = Schemas["BookingSettingsPatch"];
export type BookingOptions = Schemas["BookingOptionsOut"];
export type Service = Schemas["ServiceOut"];
export type ServiceIn = Schemas["ServiceIn"];
export type ServicePatch = Schemas["ServicePatch"];
export type Staff = Schemas["StaffOut"];
export type StaffPatch = Schemas["StaffPatch"];
export type HoursInterval = Schemas["HoursInterval"];
export type AvailabilityException = Schemas["ExceptionOut"];
export type AvailabilityExceptionIn = Schemas["ExceptionIn"];
export type Booking = Schemas["BookingOut"];
export type Role = "owner" | "manager" | "staff";
export type BookingIn = Schemas["BookingIn"];
export type Slot = Schemas["SlotOut"];
export type Customer = Schemas["CustomerOut"];
export type CustomerIn = Schemas["CustomerIn"];
export type CustomerPatch = Schemas["CustomerPatch"];
