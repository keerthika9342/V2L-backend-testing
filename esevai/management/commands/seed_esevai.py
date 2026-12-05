"""Seed only government services that a citizen can submit online themselves."""
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from accounts.models import User
from esevai.models import (
    ESevaiApplicationStep,
    ESevaiCategory,
    ESevaiRequiredDocument,
    ESevaiService,
)         
from esevai.guide_images import GUIDE_IMAGES


SERVICES = [
    {
        "category": "Identity and Citizen Records",
        "category_description": "Online identity and electoral services submitted by citizens.",
        "name": "Aadhaar Address Update",
        "short_description": "Update your Aadhaar address online when eligible for document-based update.",
        "description": "Submit an address update request through UIDAI's official myAadhaar portal using a valid proof of address.",
        "eligibility": "A resident with an Aadhaar number and a valid proof of address accepted by UIDAI. Online document-based update is available only when UIDAI permits it for the request.",
        "documents": ["Aadhaar number", "UIDAI-accepted proof of address"],
        "url": "https://myaadhaar.uidai.gov.in/",
        "media": "aadhaar_address_update",
        "service_image": "aadhaar_address_update.jpg",
    },
    {
        "category": "Identity and Citizen Records",
        "category_description": "Online identity and electoral services submitted by citizens.",
        "name": "Voter ID New Registration",
        "short_description": "Submit Form 6 online to register as a new voter.",
        "description": "Apply online for inclusion of your name in the electoral roll through the Election Commission of India's Voters' Services Portal.",
        "eligibility": "An Indian citizen who is 18 years or older on the qualifying date and ordinarily resident in the constituency.",
        "documents": ["Age proof", "Address proof", "Recent photograph"],
        "url": "https://voters.eci.gov.in/",
        "media": "voter_id_new_registration",
        "service_image": "voter_id_new_registration.jpg",
    },
    {
        "category": "Identity and Citizen Records",
        "category_description": "Online identity and electoral services submitted by citizens.",
        "name": "Voter ID Address Update",
        "short_description": "Submit Form 8 online to update your electoral-roll address.",
        "description": "Request a change of residence or correction in the electoral roll through the official Voters' Services Portal.",
        "eligibility": "An enrolled voter requesting a change of residence or an eligible correction in their electoral-roll record.",
        "documents": ["Existing EPIC details", "Address proof", "Mobile number for verification"],
        "url": "https://voters.eci.gov.in/",
        "media": "voter_id_address_update",
        "service_image": "voter_id_address_update.jpg",
    },
    {
        "category": "Tax and Business Registrations",
        "category_description": "Self-service registrations and filings on official tax portals.",
        "name": "Income Tax Return Filing",
        "short_description": "File an eligible income-tax return online.",
        "description": "Prepare and submit an income-tax return through the official Income Tax e-Filing portal using your own account.",
        "eligibility": "A taxpayer required or choosing to file a return for the relevant assessment year, with a valid PAN and access to the e-Filing account.",
        "documents": ["PAN", "Form 16 or income records", "Interest and investment records", "Bank account details"],
        "url": "https://www.incometax.gov.in/iec/foportal/",
        "media": "income_tax_return_filing",
        "service_image": "income_tax_return_filing.jpg",
    },
    {
        "category": "Tax and Business Registrations",
        "category_description": "Self-service registrations and filings on official tax portals.",
        "name": "Udyam MSME Registration",
        "short_description": "Register an eligible enterprise online for an Udyam Registration Number.",
        "description": "Complete the Udyam registration process directly on the Ministry of MSME portal using Aadhaar-based verification.",
        "eligibility": "An entrepreneur or eligible enterprise seeking MSME registration under the Udyam rules.",
        "documents": ["Aadhaar", "PAN", "GSTIN where applicable", "Enterprise and bank details"],
        "url": "https://udyamregistration.gov.in/",
        "media": "udyam_msme_registration",
        "service_image": "udyam_msme_registration.jpg",
    },
    {
        "category": "Tax and Business Registrations",
        "category_description": "Self-service registrations and filings on official tax portals.",
        "name": "GST Registration",
        "short_description": "Apply online for GST registration through the official GST portal.",
        "description": "Submit a GST registration application directly on the Government GST portal with the required business and promoter details.",
        "eligibility": "A business or person liable or otherwise eligible for GST registration under the applicable GST rules.",
        "documents": ["PAN", "Aadhaar or authorised signatory ID", "Business constitution proof", "Principal place of business proof", "Bank details"],
        "url": "https://www.gst.gov.in/",
        "media": "gst_registration",
        "service_image": "gst_registration.jpg",
    },
    {
        "category": "Social Security and Welfare",
        "category_description": "Online enrolment and account services citizens can submit themselves.",
        "name": "e-Shram Registration",
        "short_description": "Register as an unorganised worker on the official e-Shram portal.",
        "description": "Create or update an e-Shram record directly through the Ministry of Labour and Employment portal.",
        "eligibility": "An unorganised worker aged 16 to 59 who is not a member of EPFO, ESIC, or a government-funded NPS scheme.",
        "documents": ["Aadhaar", "Aadhaar-linked mobile number", "Bank account details", "Occupation details"],
        "url": "https://eshram.gov.in/",
        "media": "eshram_registration",
        "service_image": "eshram_registration.jpg",
    },
    {
        "category": "Social Security and Welfare",
        "category_description": "Online enrolment and account services citizens can submit themselves.",
        "name": "PM-KISAN e-KYC",
        "short_description": "Complete PM-KISAN e-KYC online using the official portal.",
        "description": "Complete the beneficiary e-KYC process through the PM-KISAN portal using Aadhaar authentication when available.",
        "eligibility": "An existing PM-KISAN beneficiary whose Aadhaar details can be authenticated through the available online method.",
        "documents": ["Aadhaar number", "Aadhaar-linked mobile number"],
        "url": "https://pmkisan.gov.in/",
        "media": "pm_kisan_ekyc",
        "service_image": "pm_kisan_ekyc.jpg",
    },
]


def _steps(service):
    if service.name == "Aadhaar Address Update":
        return [
            ("Open MyAadhaar and Log In", "Visit the official MyAadhaar portal and log in with your Aadhaar number and the OTP sent to your registered mobile number.", "Use only myaadhaar.uidai.gov.in. Your Aadhaar must have a registered mobile number for OTP authentication."),
            ("Select Address Update", "From the MyAadhaar services dashboard, choose Address Update to start an address change request.", "Use the online address update service only if it is available for your request."),
            ("Enter the New Address", "Fill in your house or building number, street or locality, town or city, district, state, and PIN code.", "Enter the address exactly as it appears on your valid proof-of-address document."),
            ("Upload Address Proof", "Upload a clear, complete image or PDF of a valid proof-of-address document accepted by UIDAI.", "Ensure the document is readable and the address matches the details entered in the form."),
            ("Review Details and Pay", "Check the new address and uploaded proof, correct any errors, and complete the payment shown on the official portal.", "Confirm all details before paying. The portal displays the applicable fee and payment options."),
            ("Submit and Track the Request", "Submit the request, save the Service Request Number (SRN) from the acknowledgement, and use it to check the update status.", "Keep the SRN and acknowledgement until the address update is complete."),
        ]

    if service.name == "Voter ID Address Update":
        return [
            ("Open the Voters' Services Portal", "Visit the official Election Commission of India Voters' Services Portal.", "Use voters.eci.gov.in for voter services."),
            ("Log In or Create an Account", "Log in with your registered mobile number or email. If you are new to the portal, create an account first.", "Use an account and contact details you can access for verification and updates."),
            ("Choose Form 8", "Open the Forms section and select Form 8 for correction or shifting of residence in the electoral roll.", "Choose the service that matches your request to update your voter record."),
            ("Select Shifting of Residence and Enter the New Address", "Choose Shifting of Residence, then enter your new house, street, town, district, state, and PIN code.", "Check the spelling and make sure the new address is complete and accurate."),
            ("Upload Address Proof and Review", "Upload a clear, self-attested document accepted by the Election Commission as proof of your new address, then review the form.", "The address proof should support the address entered in Form 8."),
            ("Submit and Track the Application", "Accept the declaration, submit Form 8, save the application reference number, and use it to track the request status.", "Keep the reference number and acknowledgement for future status checks."),
        ]

    if service.name == "e-Shram Registration":
        return [
            ("Open the e-Shram Portal", "Visit the official e-Shram website and choose Register on eShram for self-registration.", "Use eshram.gov.in. Self-registration is available online for eligible unorganised workers."),
            ("Enter Aadhaar and Verify OTP", "Enter your Aadhaar number and Aadhaar-linked mobile number, give the required consent, and verify the OTP sent to your phone.", "Keep your Aadhaar-linked mobile active. If it is not linked, update it at an Aadhaar Seva Kendra."),
            ("Enter Personal Details", "Fill in your name, date of birth, gender, and other personal details as they appear on Aadhaar, then continue.", "Check every detail against Aadhaar; mismatches may prevent registration."),
            ("Enter Address and Occupation Details", "Provide your current address and select your occupation, work type, and employment details from the available options.", "Enter accurate address and occupation information before continuing."),
            ("Preview and Verify Details", "Review your personal, contact, address, and occupation details, confirm the declaration, and continue to submit.", "Correct errors before submission and make sure the declaration is accurate."),
            ("Submit and Download the e-Shram Card", "Submit the registration, note your Universal Account Number (UAN), and download or print your e-Shram card.", "Save the UAN and card securely for future login and updates. Registration is free."),
        ]

    if service.name == "PM-KISAN e-KYC":
        return [
            ("Open the PM-KISAN Portal", "Visit the official PM-KISAN website and locate the e-KYC option in the Farmers Corner.", "Use pmkisan.gov.in. e-KYC is required for registered PM-KISAN farmers."),
            ("Choose e-KYC", "Select e-KYC from the Farmers Corner to open the Aadhaar verification form.", "Make sure you are using the e-KYC service, not new farmer registration."),
            ("Enter Aadhaar and CAPTCHA", "Enter the farmer's Aadhaar number, complete the CAPTCHA shown on the page, and select Search.", "Check the Aadhaar number before submitting the search."),
            ("Verify Aadhaar OTP", "Enter the OTP sent to the Aadhaar-linked mobile number and select Verify OTP.", "Keep the linked mobile phone available; request a new OTP if the previous one expires."),
            ("Review and Submit e-KYC", "Review the displayed farmer details and submit to complete the e-KYC verification.", "If any displayed details are incorrect, resolve them through the official portal before proceeding."),
            ("Check e-KYC Status", "Use the portal's status service to confirm that the farmer's e-KYC status is marked completed.", "Save the confirmation for your records and contact the official helpdesk if the status does not update."),
        ]

    if service.name == "GST Registration":
        return [
            ("Open the GST Portal", "Visit the official GST portal and select Services > Registration > New Registration.", "Use gst.gov.in and check the portal address before entering taxpayer information."),
            ("Enter Basic Registration Details", "Choose the taxpayer type, state and district, then enter the legal business name, PAN, email, mobile number, and CAPTCHA. Select Proceed.", "Use the business name and PAN as recorded with the tax authorities. Keep access to the registered email and mobile."),
            ("Verify OTP and Save the TRN", "Verify the OTPs sent to the registered mobile number and email address. After verification, note the Temporary Reference Number (TRN).", "Save the TRN securely; you will need it to continue Part B of the application."),
            ("Complete the GST Registration Form", "Log in with the TRN and complete the application sections for business, promoters, authorised signatory, principal place, goods and services, and supporting documents.", "Enter accurate information and upload clear, valid documents in the formats allowed by the portal."),
            ("Review, Verify, and Submit", "Review the application, accept the declaration, select the available verification method, and submit the registration form.", "Check every section before submission. Follow the portal's verification instructions."),
            ("Save the ARN and Track the Application", "After submission, save the Application Reference Number (ARN) and acknowledgement, then use the ARN to track the application on the GST portal.", "Keep the ARN for future status checks and respond to any portal notices."),
        ]

    if service.name == "Income Tax Return Filing":
        return [
            ("Open the Income Tax e-Filing Portal", "Visit the official Income Tax e-Filing portal and log in with your registered account.", "Use incometax.gov.in and keep your PAN-based login credentials available."),
            ("Log In and Verify Your Account", "Enter your PAN and password, then complete the OTP verification sent to your registered contact method.", "Use your own account and never share your password or OTP."),
            ("Select Assessment Year and ITR Form", "Choose the assessment year, select the filing mode, and pick the ITR form that applies to your income sources.", "If you are unsure which form applies, check the official eligibility guidance or consult a tax professional."),
            ("Fill in the Income Tax Return", "Review personal information and enter or confirm income, deductions, taxes paid, bank account, and other required details.", "Use accurate figures supported by your income records and tax documents."),
            ("Preview, Validate, and Submit", "Preview the complete return, validate it for errors, accept the declaration, and submit it on the portal.", "Correct validation errors and review the tax summary before submitting."),
            ("e-Verify and Download ITR-V", "After submission, complete e-verification using an available method. Once verified, download the ITR-V acknowledgement for your records.", "Submission is not fully complete until the return is e-verified. Keep the acknowledgement safely."),
        ]

    if service.name == "Udyam MSME Registration":
        return [
            ("Open Udyam Registration Portal", "Go to the official Udyam Registration website and choose 'For New Entrepreneurs - New Registration'.", "Use the official portal at udyamregistration.gov.in. Registration is free."),
            ("Fill Basic Details", "Enter the entrepreneur's Aadhaar number, name, mobile number, and email address. Choose the type of entrepreneur and complete the CAPTCHA.", "Make sure the name and mobile number match Aadhaar details."),
            ("Verify Aadhaar OTP", "Enter the OTP sent to the Aadhaar-linked mobile number to verify the applicant and continue.", "If the OTP does not arrive, use Resend OTP after the portal's waiting period."),
            ("Fill Business Details", "Enter the enterprise name, type, PAN, commencement date, social category, gender, major activity, NIC code, and business address.", "Check PAN, enterprise type, address, and NIC code carefully before continuing."),
            ("Review Details and Submit", "Review the personal and business information, confirm the declaration, and submit the application.", "Correct any errors before submission. Save the Udyam Registration Number (URN) shown after submission."),
            ("Download Udyam Certificate", "After successful submission, note the URN and download the Udyam Registration Certificate PDF. Keep it for future use.", "You can print or save the certificate digitally. No physical document submission is required."),
        ]

    return [
        ("Select the required service", "Open the E-Sevai page and find the government service you want to apply for.", "Choose the service that matches your requirement."),
        ("Open View Details", "Click View Details to view complete service information, eligibility, required documents, and instructions.", "Read the service information before starting."),
        ("Click Steps for Apply", "Open the complete application procedure from the service details page.", "Follow each visual step for this service."),
        ("Follow the application procedure", "Complete the official application form, enter applicant details, upload documents, and submit the request.", "Keep your documents and mobile phone ready."),
        ("Review the application", "Check the entered information and uploaded documents before final submission.", "Correct any mistake before submitting."),
        ("Save the acknowledgement", "Save or download the acknowledgement and application reference number.", "Use the reference number to track your application."),
        ("Apply Now", "When you are ready, click Apply Now to start the application on this website.", "Make sure you understand the procedure before beginning."),
    ]


class Command(BaseCommand):
    help = "Seeds only citizen self-service government e-Sevai services."

    @transaction.atomic
    def handle(self, *args, **options):
        creator = User.objects.filter(role__in=["admin", "super_admin"]).first()
        if not creator:
            raise CommandError("No admin user found. Run `python manage.py seed_admin` first.")

        names = {item["name"] for item in SERVICES}
        stale_services = ESevaiService.objects.filter(
            Q(is_active=False) | ~Q(name__in=names)
        )
        retained_service_count = 0
        for stale_service in stale_services:
            if stale_service.applications.exists():
                stale_service.is_active = False
                stale_service.save(update_fields=["is_active", "updated_at"])
                retained_service_count += 1
            else:
                stale_service.delete()
        service_count = 0

        for item in SERVICES:
            category, _ = ESevaiCategory.objects.update_or_create(
                name=item["category"],
                defaults={"description": item["category_description"], "is_active": True},
            )
            defaults = {  
                "category": category,
                "short_description": item["short_description"],
                "description": item["description"],
                "guide_description": item["description"],
                "guide_eligibility": item["eligibility"],
                "guide_notes": "This is a citizen self-service online process. Keep the official acknowledgement for tracking.",
                "official_portal_url": item["url"],
                "steps_media_name": item["media"],
                "service_fee": "0.00",
                "payment_required": False,
                "processing_time": "As stated by the official portal",
                "instructions": "Complete the process yourself on the official government portal.",
                "terms": "Eligibility, fees, verification, and processing are governed by the concerned department.",
                "is_active": True,
                "created_by": creator,
            }
            image_name = item.get("service_image")
            image_path = Path(settings.MEDIA_ROOT) / "esevai" / "service_images" / image_name if image_name else None
            if image_path and image_path.is_file():
                defaults["service_image"] = f"esevai/service_images/{image_name}"

            service, _ = ESevaiService.objects.update_or_create(
                name=item["name"],
                defaults=defaults,
            )
            for order, document_name in enumerate(item["documents"], start=1):
                ESevaiRequiredDocument.objects.update_or_create(
                    service=service,
                    document_name=document_name,
                    defaults={"is_required": True, "order": order, "allowed_file_types": "pdf,jpg,jpeg,png", "max_file_size_mb": 5},
                )
            steps = _steps(service)
            image_filenames = GUIDE_IMAGES.get(item["media"], ())
            for number, (title, description, instruction) in enumerate(steps, start=1):
                image_filename = image_filenames[number - 1] if number <= len(image_filenames) else None
                image_path = (
                    Path(settings.MEDIA_ROOT) / "esevai" / "application_steps" / image_filename
                    if image_filename
                    else None
                )
                step_defaults = {
                    "title": title,
                    "description": description,
                    "instruction": instruction,
                    "is_active": True,
                }
                if image_path and image_path.is_file():
                    step_defaults["image"] = f"esevai/application_steps/{image_path.name}"
                ESevaiApplicationStep.objects.update_or_create(
                    service=service,
                    step_number=number,
                    defaults=step_defaults,
                )
            service.application_steps.filter(step_number__gt=len(steps)).update(is_active=False)
            service_count += 1

        message = f"E-Sevai seed complete: {service_count} self-service services active."
        if retained_service_count:
            message += f" {retained_service_count} old service(s) retained inactive because applications reference them."
        self.stdout.write(self.style.SUCCESS(message))
