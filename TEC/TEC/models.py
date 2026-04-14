from django.db import models


from django.db.models.signals import post_save
from django.dispatch import receiver

class Filer(models.Model):
    filer_ident = models.CharField(
        primary_key=True,
        max_length=20,
        db_column="filerIdent",
    )

    filer_type_cd = models.CharField(
        max_length=10,
        blank=True,
        db_column="filerTypeCd",
    )
    filer_name = models.CharField(
        max_length=255,
        blank=True,
        db_column="filerName",
    )

    billionaire = models.BooleanField(
        default=False,
    )

    republican = models.BooleanField(
        default=False,
    )

    democrat = models.BooleanField(
        default=False,
    )

    is_pac = models.BooleanField(
        default=False,
    )

    is_inactive_pac = models.BooleanField(
        default=False, help_text="if this is True, then is_pac should also be True. Used to identify TERMINATED, DISSOLVED, INACTIVE, etc. PACS."
    )

    sus = models.BooleanField(
        default=False, help_text="Personal marker indicating that I have further research to do on the Filer or Contributor. Serves only to remind me that I didnt finish something",
    )

    incumbent = models.BooleanField(
        default=False, help_text="Manual-entry field to distinguish incumbents."
    )

    unexpend_contrib_filer_flag = models.CharField(
        max_length=1,
        blank=True,
        db_column="unexpendContribFilerFlag",
    )
    modified_elect_cycle_flag = models.CharField(
        max_length=1,
        blank=True,
        db_column="modifiedElectCycleFlag",
    )
    filer_jdi_cd = models.CharField(
        max_length=50,
        blank=True,
        db_column="filerJdiCd",
    )
    committee_status_cd = models.CharField(
        max_length=50,
        blank=True,
        db_column="committeeStatusCd",
    )
    cta_seek_office_cd = models.CharField(
        max_length=50,
        blank=True,
        db_column="ctaSeekOfficeCd",
    )
    cta_seek_office_district = models.CharField(
        max_length=50,
        blank=True,
        db_column="ctaSeekOfficeDistrict",
    )
    cta_seek_office_place = models.CharField(
        max_length=50,
        blank=True,
        db_column="ctaSeekOfficePlace",
    )
    cta_seek_office_descr = models.CharField(
        max_length=255,
        blank=True,
        db_column="ctaSeekOfficeDescr",
    )
    cta_seek_office_county_cd = models.CharField(
        max_length=50,
        blank=True,
        db_column="ctaSeekOfficeCountyCd",
    )
    cta_seek_office_county_descr = models.CharField(
        max_length=255,
        blank=True,
        db_column="ctaSeekOfficeCountyDescr",
    )

    filer_persent_type_cd = models.CharField(
        max_length=50,
        blank=True,
        db_column="filerPersentTypeCd",
    )
    filer_name_organization = models.CharField(
        max_length=255,
        blank=True,
        db_column="filerNameOrganization",
    )
    filer_name_last = models.CharField(
        max_length=100,
        blank=True,
        db_column="filerNameLast",
    )
    filer_name_suffix_cd = models.CharField(
        max_length=20,
        blank=True,
        db_column="filerNameSuffixCd",
    )
    filer_name_first = models.CharField(
        max_length=100,
        blank=True,
        db_column="filerNameFirst",
    )
    filer_name_prefix_cd = models.CharField(
        max_length=20,
        blank=True,
        db_column="filerNamePrefixCd",
    )
    filer_name_short = models.CharField(
        max_length=255,
        blank=True,
        db_column="filerNameShort",
    )

    filer_street_addr1 = models.CharField(
        max_length=255,
        blank=True,
        db_column="filerStreetAddr1",
    )
    filer_street_addr2 = models.CharField(
        max_length=255,
        blank=True,
        db_column="filerStreetAddr2",
    )
    filer_street_city = models.CharField(
        max_length=100,
        blank=True,
        db_column="filerStreetCity",
    )
    filer_street_state_cd = models.CharField(
        max_length=2,
        blank=True,
        db_column="filerStreetStateCd",
    )
    filer_street_county_cd = models.CharField(
        max_length=100,
        blank=True,
        db_column="filerStreetCountyCd",
    )
    filer_street_country_cd = models.CharField(
        max_length=3,
        blank=True,
        db_column="filerStreetCountryCd",
    )
    filer_street_postal_code = models.CharField(
        max_length=20,
        blank=True,
        db_column="filerStreetPostalCode",
    )
    filer_street_region = models.CharField(
        max_length=50,
        blank=True,
        db_column="filerStreetRegion",
    )

    filer_mailing_addr1 = models.CharField(
        max_length=255,
        blank=True,
        db_column="filerMailingAddr1",
    )
    filer_mailing_addr2 = models.CharField(
        max_length=255,
        blank=True,
        db_column="filerMailingAddr2",
    )
    filer_mailing_city = models.CharField(
        max_length=100,
        blank=True,
        db_column="filerMailingCity",
    )
    filer_mailing_state_cd = models.CharField(
        max_length=2,
        blank=True,
        db_column="filerMailingStateCd",
    )
    filer_mailing_county_cd = models.CharField(
        max_length=100,
        blank=True,
        db_column="filerMailingCountyCd",
    )
    filer_mailing_country_cd = models.CharField(
        max_length=3,
        blank=True,
        db_column="filerMailingCountryCd",
    )
    filer_mailing_postal_code = models.CharField(
        max_length=20,
        blank=True,
        db_column="filerMailingPostalCode",
    )
    filer_mailing_region = models.CharField(
        max_length=50,
        blank=True,
        db_column="filerMailingRegion",
    )

    filer_primary_usa_phone_flag = models.CharField(
        max_length=1,
        blank=True,
        db_column="filerPrimaryUsaPhoneFlag",
    )
    filer_primary_phone_number = models.CharField(
        max_length=25,
        blank=True,
        db_column="filerPrimaryPhoneNumber",
    )
    filer_primary_phone_ext = models.CharField(
        max_length=10,
        blank=True,
        db_column="filerPrimaryPhoneExt",
    )

    filer_hold_office_cd = models.CharField(
        max_length=50,
        blank=True,
        db_column="filerHoldOfficeCd",
    )
    filer_hold_office_district = models.CharField(
        max_length=50,
        blank=True,
        db_column="filerHoldOfficeDistrict",
    )
    filer_hold_office_place = models.CharField(
        max_length=50,
        blank=True,
        db_column="filerHoldOfficePlace",
    )
    filer_hold_office_descr = models.CharField(
        max_length=255,
        blank=True,
        db_column="filerHoldOfficeDescr",
    )
    filer_hold_office_county_cd = models.CharField(
        max_length=50,
        blank=True,
        db_column="filerHoldOfficeCountyCd",
    )
    filer_hold_office_county_descr = models.CharField(
        max_length=255,
        blank=True,
        db_column="filerHoldOfficeCountyDescr",
    )

    filer_filerpers_status_cd = models.CharField(
        max_length=50,
        blank=True,
        db_column="filerFilerpersStatusCd",
    )
    filer_eff_start_dt = models.CharField(
        max_length=8,
        blank=True,
        db_column="filerEffStartDt",
    )
    filer_eff_stop_dt = models.CharField(
        max_length=8,
        blank=True,
        db_column="filerEffStopDt",
    )

    contest_seek_office_cd = models.CharField(
        max_length=50,
        blank=True,
        db_column="contestSeekOfficeCd",
    )
    contest_seek_office_district = models.CharField(
        max_length=50,
        blank=True,
        db_column="contestSeekOfficeDistrict",
    )
    contest_seek_office_place = models.CharField(
        max_length=50,
        blank=True,
        db_column="contestSeekOfficePlace",
    )
    contest_seek_office_descr = models.CharField(
        max_length=255,
        blank=True,
        db_column="contestSeekOfficeDescr",
    )
    contest_seek_office_county_cd = models.CharField(
        max_length=50,
        blank=True,
        db_column="contestSeekOfficeCountyCd",
    )
    contest_seek_office_county_descr = models.CharField(
        max_length=255,
        blank=True,
        db_column="contestSeekOfficeCountyDescr",
    )

    treas_persent_type_cd = models.CharField(
        max_length=50,
        blank=True,
        db_column="treasPersentTypeCd",
    )
    treas_name_organization = models.CharField(
        max_length=255,
        blank=True,
        db_column="treasNameOrganization",
    )
    treas_name_last = models.CharField(
        max_length=100,
        blank=True,
        db_column="treasNameLast",
    )
    treas_name_suffix_cd = models.CharField(
        max_length=20,
        blank=True,
        db_column="treasNameSuffixCd",
    )
    treas_name_first = models.CharField(
        max_length=100,
        blank=True,
        db_column="treasNameFirst",
    )
    treas_name_prefix_cd = models.CharField(
        max_length=20,
        blank=True,
        db_column="treasNamePrefixCd",
    )
    treas_name_short = models.CharField(
        max_length=255,
        blank=True,
        db_column="treasNameShort",
    )

    treas_street_addr1 = models.CharField(
        max_length=255,
        blank=True,
        db_column="treasStreetAddr1",
    )
    treas_street_addr2 = models.CharField(
        max_length=255,
        blank=True,
        db_column="treasStreetAddr2",
    )
    treas_street_city = models.CharField(
        max_length=100,
        blank=True,
        db_column="treasStreetCity",
    )
    treas_street_state_cd = models.CharField(
        max_length=2,
        blank=True,
        db_column="treasStreetStateCd",
    )
    treas_street_county_cd = models.CharField(
        max_length=100,
        blank=True,
        db_column="treasStreetCountyCd",
    )
    treas_street_country_cd = models.CharField(
        max_length=3,
        blank=True,
        db_column="treasStreetCountryCd",
    )
    treas_street_postal_code = models.CharField(
        max_length=20,
        blank=True,
        db_column="treasStreetPostalCode",
    )
    treas_street_region = models.CharField(
        max_length=50,
        blank=True,
        db_column="treasStreetRegion",
    )

    treas_mailing_addr1 = models.CharField(
        max_length=255,
        blank=True,
        db_column="treasMailingAddr1",
    )
    treas_mailing_addr2 = models.CharField(
        max_length=255,
        blank=True,
        db_column="treasMailingAddr2",
    )
    treas_mailing_city = models.CharField(
        max_length=100,
        blank=True,
        db_column="treasMailingCity",
    )
    treas_mailing_state_cd = models.CharField(
        max_length=2,
        blank=True,
        db_column="treasMailingStateCd",
    )
    treas_mailing_county_cd = models.CharField(
        max_length=100,
        blank=True,
        db_column="treasMailingCountyCd",
    )
    treas_mailing_country_cd = models.CharField(
        max_length=3,
        blank=True,
        db_column="treasMailingCountryCd",
    )
    treas_mailing_postal_code = models.CharField(
        max_length=20,
        blank=True,
        db_column="treasMailingPostalCode",
    )
    treas_mailing_region = models.CharField(
        max_length=50,
        blank=True,
        db_column="treasMailingRegion",
    )

    treas_primary_usa_phone_flag = models.CharField(
        max_length=1,
        blank=True,
        db_column="treasPrimaryUsaPhoneFlag",
    )
    treas_primary_phone_number = models.CharField(
        max_length=25,
        blank=True,
        db_column="treasPrimaryPhoneNumber",
    )
    treas_primary_phone_ext = models.CharField(
        max_length=10,
        blank=True,
        db_column="treasPrimaryPhoneExt",
    )

    treas_appointor_name_last = models.CharField(
        max_length=100,
        blank=True,
        db_column="treasAppointorNameLast",
    )
    treas_appointor_name_first = models.CharField(
        max_length=100,
        blank=True,
        db_column="treasAppointorNameFirst",
    )
    treas_filerpers_status_cd = models.CharField(
        max_length=50,
        blank=True,
        db_column="treasFilerpersStatusCd",
    )
    treas_eff_start_dt = models.CharField(
        max_length=8,
        blank=True,
        db_column="treasEffStartDt",
    )
    treas_eff_stop_dt = models.CharField(
        max_length=8,
        blank=True,
        db_column="treasEffStopDt",
    )

    assttreas_persent_type_cd = models.CharField(
        max_length=50,
        blank=True,
        db_column="assttreasPersentTypeCd",
    )
    assttreas_name_organization = models.CharField(
        max_length=255,
        blank=True,
        db_column="assttreasNameOrganization",
    )
    assttreas_name_last = models.CharField(
        max_length=100,
        blank=True,
        db_column="assttreasNameLast",
    )
    assttreas_name_suffix_cd = models.CharField(
        max_length=20,
        blank=True,
        db_column="assttreasNameSuffixCd",
    )
    assttreas_name_first = models.CharField(
        max_length=100,
        blank=True,
        db_column="assttreasNameFirst",
    )
    assttreas_name_prefix_cd = models.CharField(
        max_length=20,
        blank=True,
        db_column="assttreasNamePrefixCd",
    )
    assttreas_name_short = models.CharField(
        max_length=255,
        blank=True,
        db_column="assttreasNameShort",
    )

    assttreas_street_addr1 = models.CharField(
        max_length=255,
        blank=True,
        db_column="assttreasStreetAddr1",
    )
    assttreas_street_addr2 = models.CharField(
        max_length=255,
        blank=True,
        db_column="assttreasStreetAddr2",
    )
    assttreas_street_city = models.CharField(
        max_length=100,
        blank=True,
        db_column="assttreasStreetCity",
    )
    assttreas_street_state_cd = models.CharField(
        max_length=2,
        blank=True,
        db_column="assttreasStreetStateCd",
    )
    assttreas_street_county_cd = models.CharField(
        max_length=100,
        blank=True,
        db_column="assttreasStreetCountyCd",
    )
    assttreas_street_country_cd = models.CharField(
        max_length=3,
        blank=True,
        db_column="assttreasStreetCountryCd",
    )
    assttreas_street_postal_code = models.CharField(
        max_length=20,
        blank=True,
        db_column="assttreasStreetPostalCode",
    )
    assttreas_street_region = models.CharField(
        max_length=50,
        blank=True,
        db_column="assttreasStreetRegion",
    )

    assttreas_primary_usa_phone_flag = models.CharField(
        max_length=1,
        blank=True,
        db_column="assttreasPrimaryUsaPhoneFlag",
    )
    assttreas_primary_phone_number = models.CharField(
        max_length=25,
        blank=True,
        db_column="assttreasPrimaryPhoneNumber",
    )
    assttreas_primary_phone_ext = models.CharField(
        max_length=10,
        blank=True,
        db_column="assttreasPrimaryPhoneExt",
    )

    assttreas_appointor_name_last = models.CharField(
        max_length=100,
        blank=True,
        db_column="assttreasAppointorNameLast",
    )
    assttreas_appointor_name_first = models.CharField(
        max_length=100,
        blank=True,
        db_column="assttreasAppointorNameFirst",
    )

    chair_persent_type_cd = models.CharField(
        max_length=50,
        blank=True,
        db_column="chairPersentTypeCd",
    )
    chair_name_organization = models.CharField(
        max_length=255,
        blank=True,
        db_column="chairNameOrganization",
    )
    chair_name_last = models.CharField(
        max_length=100,
        blank=True,
        db_column="chairNameLast",
    )
    chair_name_suffix_cd = models.CharField(
        max_length=20,
        blank=True,
        db_column="chairNameSuffixCd",
    )
    chair_name_first = models.CharField(
        max_length=100,
        blank=True,
        db_column="chairNameFirst",
    )
    chair_name_prefix_cd = models.CharField(
        max_length=20,
        blank=True,
        db_column="chairNamePrefixCd",
    )
    chair_name_short = models.CharField(
        max_length=255,
        blank=True,
        db_column="chairNameShort",
    )

    chair_street_addr1 = models.CharField(
        max_length=255,
        blank=True,
        db_column="chairStreetAddr1",
    )
    chair_street_addr2 = models.CharField(
        max_length=255,
        blank=True,
        db_column="chairStreetAddr2",
    )
    chair_street_city = models.CharField(
        max_length=100,
        blank=True,
        db_column="chairStreetCity",
    )
    chair_street_state_cd = models.CharField(
        max_length=2,
        blank=True,
        db_column="chairStreetStateCd",
    )
    chair_street_county_cd = models.CharField(
        max_length=100,
        blank=True,
        db_column="chairStreetCountyCd",
    )
    chair_street_country_cd = models.CharField(
        max_length=3,
        blank=True,
        db_column="chairStreetCountryCd",
    )
    chair_street_postal_code = models.CharField(
        max_length=20,
        blank=True,
        db_column="chairStreetPostalCode",
    )
    chair_street_region = models.CharField(
        max_length=50,
        blank=True,
        db_column="chairStreetRegion",
    )

    chair_mailing_addr1 = models.CharField(
        max_length=255,
        blank=True,
        db_column="chairMailingAddr1",
    )
    chair_mailing_addr2 = models.CharField(
        max_length=255,
        blank=True,
        db_column="chairMailingAddr2",
    )
    chair_mailing_city = models.CharField(
        max_length=100,
        blank=True,
        db_column="chairMailingCity",
    )
    chair_mailing_state_cd = models.CharField(
        max_length=2,
        blank=True,
        db_column="chairMailingStateCd",
    )
    chair_mailing_county_cd = models.CharField(
        max_length=100,
        blank=True,
        db_column="chairMailingCountyCd",
    )
    chair_mailing_country_cd = models.CharField(
        max_length=3,
        blank=True,
        db_column="chairMailingCountryCd",
    )
    chair_mailing_postal_code = models.CharField(
        max_length=20,
        blank=True,
        db_column="chairMailingPostalCode",
    )
    chair_mailing_region = models.CharField(
        max_length=50,
        blank=True,
        db_column="chairMailingRegion",
    )

    chair_primary_usa_phone_flag = models.CharField(
        max_length=1,
        blank=True,
        db_column="chairPrimaryUsaPhoneFlag",
    )
    chair_primary_phone_number = models.CharField(
        max_length=25,
        blank=True,
        db_column="chairPrimaryPhoneNumber",
    )
    chair_primary_phone_ext = models.CharField(
        max_length=10,
        blank=True,
        db_column="chairPrimaryPhoneExt",
    )

    class Meta:
        db_table = "filer"

    def __str__(self):
        return f"{self.filer_ident} - {self.filer_name or self.filer_name_short}"


class Contributor(models.Model):
    id = models.BigAutoField(primary_key=True)

    canonical_name = models.CharField(
        max_length=255,
        db_index=True,
    )

    other_names = models.ManyToManyField(
        "self",
        blank=True,
        help_text="this field links all Contributors that we know to be the same. This can be done through Filer.linked_contributors as well. the command clique_contributor_other_names updates these"
    )

    primary_name = models.BooleanField(
        default=False,
        help_text="when combining contributions in our reports using other_names, 1 of the Contributors should be designed primary for display purposes"
    )

    linked_filer = models.ForeignKey(
        "Filer",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="linked_contributors",
    )

    billionaire = models.BooleanField(
        default=False,
    )

    republican = models.BooleanField(
        default=False,
    )

    democrat = models.BooleanField(
        default=False,
    )

    sus = models.BooleanField(
        default=False, help_text="Personal marker indicating that I have further research to do on the Filer or Contributor. Serves only to remind me that I didnt finish something",
    )

    contributor_persent_type_cd = models.CharField(
        max_length=20,
        blank=True,
        db_column="contributorPersentTypeCd",
    )
    contributor_name_organization = models.CharField(
        max_length=255,
        blank=True,
        db_column="contributorNameOrganization",
    )
    contributor_name_last = models.CharField(
        max_length=100,
        blank=True,
        db_column="contributorNameLast",
    )
    contributor_name_suffix_cd = models.CharField(
        max_length=100,
        blank=True,
        db_column="contributorNameSuffixCd",
    )
    contributor_name_first = models.CharField(
        max_length=100,
        blank=True,
        db_column="contributorNameFirst",
    )
    contributor_name_prefix_cd = models.CharField(
        max_length=100,
        blank=True,
        db_column="contributorNamePrefixCd",
    )
    contributor_name_short = models.CharField(
        max_length=255,
        blank=True,
        db_column="contributorNameShort",
    )

    contributor_street_addr1 = models.CharField(
        max_length=255,
        blank=True,
        db_column="contributorStreetAddr1",
    )
    contributor_street_addr2 = models.CharField(
        max_length=255,
        blank=True,
        db_column="contributorStreetAddr2",
    )
    contributor_street_city = models.CharField(
        max_length=100,
        blank=True,
        db_column="contributorStreetCity",
    )
    contributor_street_state_cd = models.CharField(
        max_length=20,
        blank=True,
        db_column="contributorStreetStateCd",
    )
    contributor_street_county_cd = models.CharField(
        max_length=100,
        blank=True,
        db_column="contributorStreetCountyCd",
    )
    contributor_street_country_cd = models.CharField(
        max_length=3,
        blank=True,
        db_column="contributorStreetCountryCd",
    )
    contributor_street_postal_code = models.CharField(
        max_length=20,
        blank=True,
        db_column="contributorStreetPostalCode",
    )
    contributor_street_region = models.CharField(
        max_length=50,
        blank=True,
        db_column="contributorStreetRegion",
    )

    contributor_employer = models.CharField(
        max_length=255,
        blank=True,
        db_column="contributorEmployer",
    )
    contributor_occupation = models.CharField(
        max_length=255,
        blank=True,
        db_column="contributorOccupation",
    )
    contributor_job_title = models.CharField(
        max_length=255,
        blank=True,
        db_column="contributorJobTitle",
    )

    contributor_pac_fein = models.CharField(
        max_length=20,
        blank=True,
        db_column="contributorPacFein",
    )
    contributor_oos_pac_flag = models.CharField(
        max_length=1,
        blank=True,
        db_column="contributorOosPacFlag",
    )

    contributor_law_firm_name = models.CharField(
        max_length=255,
        blank=True,
        db_column="contributorLawFirmName",
    )
    contributor_spouse_law_firm_name = models.CharField(
        max_length=255,
        blank=True,
        db_column="contributorSpouseLawFirmName",
    )
    contributor_parent1_law_firm_name = models.CharField(
        max_length=255,
        blank=True,
        db_column="contributorParent1LawFirmName",
    )
    contributor_parent2_law_firm_name = models.CharField(
        max_length=255,
        blank=True,
        db_column="contributorParent2LawFirmName",
    )

    class Meta:
        db_table = "contributor"
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "canonical_name",
                    "contributor_street_addr1",
                    "contributor_street_city",
                    "contributor_street_state_cd",
                    "contributor_street_postal_code",
                ],
                name="uniq_contributor_name_address",
            ),
        ]

    def __str__(self):
        return self.canonical_name

@receiver(post_save, sender=Contributor)
def _contributor_autolink_other_names(sender, instance: "Contributor", **kwargs):
    if not instance.linked_filer_id:
        return
    peer_ids = list(
        sender.objects.filter(linked_filer_id=instance.linked_filer_id)
        .exclude(pk=instance.pk)
        .values_list("pk", flat=True)
    )
    for i in range(0, len(peer_ids), 5000):
        instance.other_names.add(*peer_ids[i : i + 5000])


class Contribution(models.Model):
    record_type = models.CharField(
        max_length=10,
        db_column="recordType",
    )
    form_type_cd = models.CharField(
        max_length=10,
        db_column="formTypeCd",
    )
    sched_form_type_cd = models.CharField(
        max_length=10,
        db_column="schedFormTypeCd",
    )
    report_info_ident = models.CharField(
        max_length=20,
        db_column="reportInfoIdent",
    )
    received_dt = models.DateField(
        null=True,
        blank=True,
        db_column="receivedDt",
    )
    info_only_flag = models.CharField(
        max_length=1,
        blank=True,
        db_column="infoOnlyFlag",
    )

    filer = models.ForeignKey(
        Filer,
        on_delete=models.CASCADE,
        related_name="contributions",
        db_column="filerIdent",
    )

    contribution_info_id = models.CharField(
        max_length=20,
        unique=True,
        db_column="contributionInfoId",
    )
    contribution_dt = models.DateField(
        null=True,
        blank=True,
        db_column="contributionDt",
    )
    contribution_amount = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        null=True,
        blank=True,
        db_column="contributionAmount",
    )
    contribution_descr = models.TextField(
        blank=True,
        db_column="contributionDescr",
    )

    itemize_flag = models.CharField(
        max_length=1,
        blank=True,
        db_column="itemizeFlag",
    )
    travel_flag = models.CharField(
        max_length=1,
        blank=True,
        db_column="travelFlag",
    )

    contributor = models.ForeignKey(
        Contributor,
        on_delete=models.PROTECT,
        related_name="contributions",
    )

    class Meta:
        db_table = "contribution"
        indexes = [
            models.Index(fields=["contribution_dt"]),
            models.Index(fields=["filer"]),
            models.Index(fields=["contributor"]),
            models.Index(fields=["record_type"]),
        ]

    def __str__(self):
        return self.contribution_info_id

    @property
    def is_pledge(self) -> bool:
        return self.record_type == "PLDG"

    @property
    def is_contribution(self) -> bool:
        return self.record_type == "RCPT"


class Expenditure(models.Model):
    record_type = models.CharField(
        max_length=10,
        db_column="recordType",
    )
    form_type_cd = models.CharField(
        max_length=10,
        db_column="formTypeCd",
    )
    sched_form_type_cd = models.CharField(
        max_length=10,
        db_column="schedFormTypeCd",
    )
    report_info_ident = models.CharField(
        max_length=20,
        db_column="reportInfoIdent",
    )
    received_dt = models.DateField(
        null=True,
        blank=True,
        db_column="receivedDt",
    )
    info_only_flag = models.CharField(
        max_length=1,
        blank=True,
        db_column="infoOnlyFlag",
    )

    filer = models.ForeignKey(
        Filer,
        on_delete=models.CASCADE,
        related_name="expenditures",
        db_column="filerIdent",
    )

    expend_info_id = models.CharField(
        max_length=20,
        unique=True,
        db_column="expendInfoId",
    )
    expend_dt = models.DateField(
        null=True,
        blank=True,
        db_column="expendDt",
    )
    expend_amount = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        null=True,
        blank=True,
        db_column="expendAmount",
    )
    expend_descr = models.TextField(
        blank=True,
        db_column="expendDescr",
    )
    expend_cat_cd = models.CharField(
        max_length=50,
        blank=True,
        db_column="expendCatCd",
    )
    expend_cat_descr = models.CharField(
        max_length=255,
        blank=True,
        db_column="expendCatDescr",
    )

    itemize_flag = models.CharField(
        max_length=1,
        blank=True,
        db_column="itemizeFlag",
    )
    travel_flag = models.CharField(
        max_length=1,
        blank=True,
        db_column="travelFlag",
    )
    political_expend_cd = models.CharField(
        max_length=10,
        blank=True,
        db_column="politicalExpendCd",
    )
    reimburse_intended_flag = models.CharField(
        max_length=1,
        blank=True,
        db_column="reimburseIntendedFlag",
    )
    src_corp_contrib_flag = models.CharField(
        max_length=1,
        blank=True,
        db_column="srcCorpContribFlag",
    )
    capital_livingexp_flag = models.CharField(
        max_length=1,
        blank=True,
        db_column="capitalLivingexpFlag",
    )

    payee_persent_type_cd = models.CharField(
        max_length=20,
        blank=True,
        db_column="payeePersentTypeCd",
    )
    payee_name_organization = models.CharField(
        max_length=255,
        blank=True,
        db_column="payeeNameOrganization",
    )
    payee_name_last = models.CharField(
        max_length=100,
        blank=True,
        db_column="payeeNameLast",
    )
    payee_name_suffix_cd = models.CharField(
        max_length=20,
        blank=True,
        db_column="payeeNameSuffixCd",
    )
    payee_name_first = models.CharField(
        max_length=100,
        blank=True,
        db_column="payeeNameFirst",
    )
    payee_name_prefix_cd = models.CharField(
        max_length=20,
        blank=True,
        db_column="payeeNamePrefixCd",
    )
    payee_name_short = models.CharField(
        max_length=255,
        blank=True,
        db_column="payeeNameShort",
    )

    payee_street_addr1 = models.CharField(
        max_length=255,
        blank=True,
        db_column="payeeStreetAddr1",
    )
    payee_street_addr2 = models.CharField(
        max_length=255,
        blank=True,
        db_column="payeeStreetAddr2",
    )
    payee_street_city = models.CharField(
        max_length=100,
        blank=True,
        db_column="payeeStreetCity",
    )
    payee_street_state_cd = models.CharField(
        max_length=2,
        blank=True,
        db_column="payeeStreetStateCd",
    )
    payee_street_county_cd = models.CharField(
        max_length=100,
        blank=True,
        db_column="payeeStreetCountyCd",
    )
    payee_street_country_cd = models.CharField(
        max_length=3,
        blank=True,
        db_column="payeeStreetCountryCd",
    )
    payee_street_postal_code = models.CharField(
        max_length=20,
        blank=True,
        db_column="payeeStreetPostalCode",
    )
    payee_street_region = models.CharField(
        max_length=50,
        blank=True,
        db_column="payeeStreetRegion",
    )

    credit_card_issuer = models.CharField(
        max_length=255,
        blank=True,
        db_column="creditCardIssuer",
    )
    repayment_dt = models.DateField(
        null=True,
        blank=True,
        db_column="repaymentDt",
    )

    class Meta:
        db_table = "expenditure"
        indexes = [
            models.Index(fields=["expend_dt"]),
            models.Index(fields=["filer"]),
            models.Index(fields=["payee_name_organization"]),
            models.Index(fields=["payee_name_last"]),
        ]

    def __str__(self):
        return self.expend_info_id
