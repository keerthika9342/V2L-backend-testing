from django.db import models
from django.core.exceptions import ValidationError


def validate_file_size(file):
    max_mb = 5
    if file.size > max_mb * 1024 * 1024:
        raise ValidationError(f'File size must be under {max_mb}MB.')


class SkillChatRoom(models.Model):
    """
    One chat room per (hirer, skill_user) pair.
    Created when hirer clicks "Chat" on a skill person's card.
    """
    hirer      = models.ForeignKey('accounts.User', on_delete=models.CASCADE, related_name='chats_as_hirer')
    skill_user = models.ForeignKey('accounts.User', on_delete=models.CASCADE, related_name='chats_as_worker')
    skill      = models.ForeignKey('work_org.SkillCategory', on_delete=models.SET_NULL, null=True, blank=True)

    # Work assignment lifecycle
    STATUS_OPEN       = 'open'
    STATUS_ASSIGNED   = 'assigned'
    STATUS_COMPLETED  = 'completed'
    STATUS_REVIEWED   = 'reviewed'

    STATUS_CHOICES = [
        (STATUS_OPEN,      'Open'),
        (STATUS_ASSIGNED,  'Assigned'),
        (STATUS_COMPLETED, 'Completed'),
        (STATUS_REVIEWED,  'Reviewed'),
    ]
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_OPEN)

    created_at  = models.DateTimeField(auto_now_add=True)
    updated_at  = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']

    def __str__(self):
        return f"{self.hirer.full_name} ↔ {self.skill_user.full_name} [{self.skill}]"


class ChatMessage(models.Model):
    FILE_IMAGE = 'image'
    FILE_PDF   = 'pdf'
    FILE_NONE  = 'none'

    FILE_TYPE_CHOICES = [
        (FILE_NONE,  'None'),
        (FILE_IMAGE, 'Image'),
        (FILE_PDF,   'PDF'),
    ]

    room      = models.ForeignKey(SkillChatRoom, on_delete=models.CASCADE, related_name='messages')
    sender    = models.ForeignKey('accounts.User', on_delete=models.CASCADE, related_name='sent_messages')
    text      = models.TextField(blank=True)
    file      = models.FileField(upload_to='chat_files/', null=True, blank=True, validators=[validate_file_size])
    file_type = models.CharField(max_length=10, choices=FILE_TYPE_CHOICES, default=FILE_NONE)
    sent_at   = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['sent_at']

    def __str__(self):
        return f"{self.sender.full_name}: {self.text[:40] or '[file]'}"

    def save(self, *args, **kwargs):
        if self.file:
            name = self.file.name.lower()
            if name.endswith(('.jpg', '.jpeg', '.png', '.gif', '.webp')):
                self.file_type = self.FILE_IMAGE
            elif name.endswith('.pdf'):
                self.file_type = self.FILE_PDF
        super().save(*args, **kwargs)


class WorkReview(models.Model):
    """
    Hirer leaves a review after skill_user marks work as completed.
    One review per chat room.
    """
    room        = models.OneToOneField(SkillChatRoom, on_delete=models.CASCADE, related_name='review')
    reviewer    = models.ForeignKey('accounts.User', on_delete=models.CASCADE, related_name='given_reviews')
    reviewed_user = models.ForeignKey('accounts.User', on_delete=models.CASCADE, related_name='received_reviews')
    rating      = models.PositiveSmallIntegerField()  # 1–5
    comment     = models.TextField(blank=True)
    charge_amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    created_at  = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.reviewer.full_name} → {self.reviewed_user.full_name}: {self.rating}★"