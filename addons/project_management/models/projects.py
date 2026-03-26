from odoo import models, fields, api
from odoo.exceptions import UserError
import logging

_logger = logging.getLogger(__name__)

class Projects(models.Model):
    _name = 'projects'
    _description = 'Quản lý dự án'
    _inherit = ['mail.thread', 'mail.activity.mixin']

    projects_id = fields.Char("Mã dự án", required=True, copy=False, readonly=True, default='New')
    projects_name = fields.Char("Tên dự án")
    
    manager_name = fields.Many2one('nhan_vien', string="Quản lý dự án")

    start_date = fields.Date("Ngày bắt đầu")
    actual_end_date = fields.Date("Ngày kết thúc thực tế")

    progress = fields.Float(
        "Tiến độ (%)",
        compute='_compute_progress',
        inverse='_inverse_progress',
        store=True,
        help="Tiến độ dự án (0-100%). Có thể nhập tay, nhưng sẽ được tính lại khi danh sách công việc thay đổi."
    )
    status = fields.Selection(
        selection=[
            ('not_started', 'Chưa bắt đầu'),
            ('in_progress', 'Đang thực hiện'),
            ('completed', 'Hoàn thành'),
            ('delayed', 'Trì hoãn'),
            ('cancelled', 'Hủy bỏ')
        ], 
        string='Trạng thái', store=True
    )

    ly_do_1 = fields.Text(string="Lý do hủy bỏ", help="Lý do hủy bỏ công việc")

    task_ids = fields.One2many(
        'cong_viec', 
        'du_an_id', 
        string='Công việc',
        help='Danh sách công việc thuộc dự án này (field du_an_id được thêm bởi module project_management)'
    )

    # ============ TRƯỜNG XÉT DUYỆT DỰ ÁN ============
    approval_state = fields.Selection([
        ('draft', 'Nháp'),
        ('pending', 'Chờ xét duyệt'),
        ('approved', 'Đã phê duyệt'),
        ('rejected', 'Từ chối')
    ], string='Trạng thái duyệt', default='draft', tracking=True)
    
    approver_id = fields.Many2one('nhan_vien', string='Người phê duyệt', readonly=True)
    approval_date = fields.Datetime(string='Ngày phê duyệt', readonly=True)
    approval_signature = fields.Binary(string='Chữ ký phê duyệt')
    rejection_reason = fields.Text(string='Lý do từ chối')

    # ============ TRƯỜNG ƯU TIÊN DỰ ÁN ============
    priority = fields.Selection([
        ('low', 'Thấp'),
        ('medium', 'Trung bình'),
        ('high', 'Cao'),
        ('urgent', 'Khẩn cấp')
    ], string='Ưu tiên dự án', default='medium', tracking=True, help='Mức độ ưu tiên thực hiện dự án')
    
    # ============ TRƯỜNG AI PRIORITIZATION RECOMMENDATION ============
    ai_priority_score = fields.Float(
        string='Điểm ưu tiên AI',
        compute='_compute_ai_priority_score',
        store=True,
        help='Điểm ưu tiên từ 0-100 được tính toán bởi AI dựa trên tiến độ, deadline và mức độ ưu tiên'
    )
    ai_priority_recommendation = fields.Selection([
        ('very_urgent', 'Rất khẩn cấp'),
        ('urgent', 'Khẩn cấp'),
        ('high', 'Ưu tiên cao'),
        ('normal', 'Bình thường'),
        ('low_priority', 'Ưu tiên thấp')
    ], string='Đề xuất ưu tiên AI', compute='_compute_ai_priority_recommendation', store=True)
    
    ai_priority_reason = fields.Text(
        string='Lý do đề xuất AI',
        compute='_compute_ai_priority_reason',
        store=True,
        help='Giải thích chi tiết từ AI về lý do đề xuất mức độ ưu tiên'
    )
    
    ai_last_updated = fields.Datetime(string='Cập nhật đề xuất lần cuối', readonly=True)

    @api.depends('task_ids.trang_thai', 'task_ids.ti_le_hoan_thanh')
    def _compute_progress(self):
        """Tính tiến độ dự án từ công việc (cong_viec)"""
        for project in self:
            if project.task_ids:
                # Tính trung bình tỷ lệ hoàn thành của tất cả công việc
                total_progress = sum(project.task_ids.mapped('ti_le_hoan_thanh'))
                project.progress = total_progress / len(project.task_ids)
            else:
                project.progress = 0.0

    def _inverse_progress(self):
        """Cho phép người dùng nhập/sửa trực tiếp tiến độ dự án trên form.

        Giá trị người dùng nhập sẽ được lưu lại.
        Khi danh sách công việc hoặc % hoàn thành công việc thay đổi,
        hàm compute vẫn sẽ tính lại để đồng bộ theo công việc.
        """
        # Không cần xử lý gì thêm, Odoo sẽ tự ghi giá trị `progress`
        # được người dùng nhập vào record.
        for project in self:
            project.progress = project.progress

    @api.depends('progress', 'priority', 'actual_end_date', 'start_date', 'status')
    def _compute_ai_priority_score(self):
        """Tính điểm ưu tiên AI dựa trên nhiều yếu tố"""
        from datetime import datetime, timedelta
        
        for project in self:
            score = 0.0
            
            # Nếu dự án đã hoàn thành hoặc bị hủy, ưu tiên thấp
            if project.status in ['completed', 'cancelled']:
                project.ai_priority_score = 10.0
                continue
            
            # 1. Yếu tố tiến độ (0-30 điểm): Dự án tiến độ thấp cần ưu tiên
            progress_score = (100 - project.progress) * 0.30  # Càng chậm càng cao
            score += progress_score
            
            # 2. Yếu tố Deadline (0-35 điểm): Dự án sắp hết hạn cần ưu tiên
            if project.actual_end_date:
                today = fields.Date.today()
                days_remaining = (project.actual_end_date - today).days
                
                if days_remaining < 0:  # Quá deadline
                    score += 35.0
                elif days_remaining == 0:  # Hôm nay deadline
                    score += 35.0
                elif days_remaining <= 7:  # 1 tuần nữa
                    score += 32.0
                elif days_remaining <= 14:  # 2 tuần nữa
                    score += 28.0
                elif days_remaining <= 30:  # 1 tháng nữa
                    score += 20.0
                else:  # Còn lâu
                    score += 5.0
            
            # 3. Yếu tố Ưu tiên người dùng (0-35 điểm)
            priority_weights = {
                'urgent': 35.0,
                'high': 25.0,
                'medium': 15.0,
                'low': 5.0
            }
            score += priority_weights.get(project.priority, 15.0)
            
            # 4. Yếu tố trạng thái (điều chỉnh)
            status_multipliers = {
                'not_started': 1.2,  # +20% nếu chưa bắt đầu
                'in_progress': 1.0,  # bình thường
                'delayed': 1.4,      # +40% nếu trễ
            }
            score *= status_multipliers.get(project.status, 1.0)
            
            # Cap score từ 0-100
            project.ai_priority_score = min(score, 100.0)
    
    @api.depends('ai_priority_score', 'status')
    def _compute_ai_priority_recommendation(self):
        """Đề xuất mức độ ưu tiên dựa trên AI score"""
        for project in self:
            if project.status in ['completed', 'cancelled']:
                project.ai_priority_recommendation = 'low_priority'
            elif project.ai_priority_score >= 80:
                project.ai_priority_recommendation = 'very_urgent'
            elif project.ai_priority_score >= 60:
                project.ai_priority_recommendation = 'urgent'
            elif project.ai_priority_score >= 45:
                project.ai_priority_recommendation = 'high'
            elif project.ai_priority_score >= 25:
                project.ai_priority_recommendation = 'normal'
            else:
                project.ai_priority_recommendation = 'low_priority'
    
    @api.depends('ai_priority_score', 'progress', 'actual_end_date', 'priority', 'status')
    def _compute_ai_priority_reason(self):
        """Sinh lý do đề xuất ưu tiên từ AI"""
        from datetime import datetime, timedelta
        
        for project in self:
            reasons = []
            
            if project.status in ['completed', 'cancelled']:
                project.ai_priority_reason = f"Dự án đã {('hoàn thành' if project.status == 'completed' else 'bị hủy')}, không cần ưu tiên."
                continue
            
            # Nguyên nhân 1: Tiến độ chậm
            if project.progress < 30:
                reasons.append(f"📊 Tiến độ rất chậm: {project.progress:.1f}% (cần tăng tốc)")
            elif project.progress < 60:
                reasons.append(f"📊 Tiến độ trung bình: {project.progress:.1f}% (cần theo dõi sát sao)")
            
            # Nguyên nhân 2: Deadline sắp đến
            if project.actual_end_date:
                today = fields.Date.today()
                days_remaining = (project.actual_end_date - today).days
                
                if days_remaining < 0:
                    reasons.append(f"⏰ ĐÃ QUỐC HẠN: {abs(days_remaining)} ngày (KHẨN CẤP!)")
                elif days_remaining == 0:
                    reasons.append(f"⏰ DEADLINE HÔM NAY (KHẨN CẤP!)")
                elif days_remaining <= 7:
                    reasons.append(f"⏰ Deadline rất gần: {days_remaining} ngày")
                elif days_remaining <= 14:
                    reasons.append(f"⏰ Còn {days_remaining} ngày để hoàn thành")
            
            # Nguyên nhân 3: Ưu tiên cao từ người dùng
            if project.priority in ['high', 'urgent']:
                priority_label = {'high': 'Cao', 'urgent': 'Khẩn cấp'}
                reasons.append(f"⭐ Ưu tiên {priority_label.get(project.priority, 'Cao')}")
            
            # Nguyên nhân 4: Trạng thái trễ
            if project.status == 'delayed':
                reasons.append("🚨 Dự án bị TRỄ HẠN - cần xây dựng lại kế hoạch")
            elif project.status == 'not_started':
                reasons.append("📌 Dự án chưa bắt đầu - cần khởi động ngay")
            
            # Kết hợp tất cả lý do
            if reasons:
                project.ai_priority_reason = "\n".join(reasons)
            else:
                project.ai_priority_reason = "Dự án đang tiến hành bình thường theo kế hoạch."

    def name_get(self):
        result = []
        for record in self:
            name = f"{record.projects_id}"

            result.append((record.id, name))
        return result
    
    budget_ids = fields.One2many('budgets', inverse_name='projects_id', string="Ngân sách Dự án")

    @api.model
    def _get_next_project_code(self):
        """Lấy mã dự án tiếp theo chưa sử dụng trong database"""
        sequence = self.env['ir.sequence'].search([('code', '=', 'projects.code')], limit=1)
        if sequence:
            # Lấy số tiếp theo từ sequence
            next_number = sequence.number_next
            # Tạo mã dự án dự kiến
            prefix = sequence.prefix or 'DA'
            padding = sequence.padding or 5
            next_code = f"{prefix}{str(next_number).zfill(padding)}"
            
            # Kiểm tra xem mã này đã tồn tại trong database chưa
            while self.search([('projects_id', '=', next_code)], limit=1):
                next_number += 1
                next_code = f"{prefix}{str(next_number).zfill(padding)}"
            
            return next_code
        return 'DA00001'

    @api.model
    def default_get(self, fields_list):
        """Hiển thị preview mã dự án trong form KHÔNG tăng sequence"""
        res = super(Projects, self).default_get(fields_list)
        if 'projects_id' in fields_list:
            res['projects_id'] = self._get_next_project_code()
        return res

    @api.model
    def create(self, vals):
        """Tự động sinh mã dự án khi lưu và đồng bộ sequence"""
        if not vals.get('projects_id') or vals.get('projects_id') == 'New':
            # Lấy mã tiếp theo chưa sử dụng
            next_code = self._get_next_project_code()
            vals['projects_id'] = next_code
            
            # Đồng bộ sequence với số vừa sử dụng
            sequence = self.env['ir.sequence'].search([('code', '=', 'projects.code')], limit=1)
            if sequence:
                # Lấy số từ mã vừa tạo (bỏ prefix)
                used_number = int(next_code.replace(sequence.prefix or 'DA', ''))
                # Cập nhật sequence để số tiếp theo là used_number + 1
                if used_number >= sequence.number_next:
                    sequence.write({'number_next': used_number + 1})
        
        project = super(Projects, self).create(vals)
        
        # Tự động phát hiện rủi ro khi tạo dự án mới (chạy async để không block)
        project.with_delay()._auto_detect_risks() if hasattr(project, 'with_delay') else project._auto_detect_risks()
        
        return project
    
    def write(self, vals):
        """Tự động phát hiện lại rủi ro khi dự án có thay đổi quan trọng"""
        result = super(Projects, self).write(vals)
        
        # Các field quan trọng trigger AI re-scan
        important_fields = {
            'progress', 'status', 'actual_end_date', 'start_date',
            'approval_state'
        }
        
        # Nếu có thay đổi về các field quan trọng, chạy lại AI
        if any(field in vals for field in important_fields):
            for project in self:
                _logger.info(f"Dự án {project.projects_id} có thay đổi quan trọng, chạy lại AI phát hiện rủi ro...")
                project._auto_detect_risks()
        
        return result

    def action_view_task_chart(self):
        """Xem biểu đồ công việc - sử dụng cong_viec"""
        self.ensure_one()  # Đảm bảo phương thức chỉ xử lý một bản ghi
        return {
            'type': 'ir.actions.act_window',
            'name': 'Biểu Đồ Công Việc',
            'res_model': 'cong_viec',
            'view_mode': 'graph',
            'domain': [('du_an_id', '=', self.id)],  # Lọc công việc theo dự án hiện tại
            'context': {'search_default_group_by_du_an_id': self.id},
            'target': 'current',
        }

    # ============ CÁC PHƯƠNG THỨC XÉT DUYỆT ============
    def action_submit_approval(self):
        """Gửi dự án đi xét duyệt"""
        for record in self:
            if not record.manager_name:
                raise UserError('Vui lòng chọn Quản lý dự án trước khi gửi xét duyệt!')
            record.approval_state = 'pending'

    def action_approve(self):
        """Phê duyệt dự án - yêu cầu có chữ ký"""
        for record in self:
            if not record.approval_signature:
                raise UserError('Vui lòng ký tên trước khi phê duyệt!')
            record.write({
                'approval_state': 'approved',
                'approver_id': record.manager_name.id,
                'approval_date': fields.Datetime.now(),
            })
            # Tự động tạo công việc cốt lõi khi phê duyệt
            record._create_core_tasks()

    def _create_core_tasks(self):
        """Tạo các công việc cốt lõi cho dự án đã được phê duyệt"""
        self.ensure_one()
        
        # Kiểm tra module quan_ly_cong_viec có được cài đặt
        try:
            CongViec = self.env['cong_viec']
        except KeyError:
            # Module chưa cài, bỏ qua
            _logger.warning(f"Module quan_ly_cong_viec chưa được cài đặt. Không thể tạo công việc tự động cho dự án {self.projects_id}")
            return
        
        # Kiểm tra manager_name (required field)
        if not self.manager_name:
            _logger.warning(f"Dự án {self.projects_id} không có quản lý dự án. Không thể tạo công việc tự động.")
            return  # Không có manager, không thể tạo công việc
        
        # Danh sách 5 công việc cốt lõi
        core_tasks = [
            {'ten': 'Khởi động dự án và thống nhất phạm vi', 'uu_tien': 'cao'},
            {'ten': 'Lên kế hoạch và phân bổ nguồn lực', 'uu_tien': 'cao'},
            {'ten': 'Kiểm tra chất lượng', 'uu_tien': 'trung_binh'},
            {'ten': 'Báo cáo định kỳ', 'uu_tien': 'trung_binh'},
            {'ten': 'Đóng gói và bàn giao', 'uu_tien': 'cao'},
        ]
        
        # Tạo công việc với error handling
        created_count = 0
        created_tasks = []
        for task in core_tasks:
            try:
                new_task = CongViec.create({
                    'ten_cong_viec': task['ten'],
                    'du_an_id': self.id,
                    'muc_do_uu_tien': task['uu_tien'],
                    'trang_thai': 'moi',
                    'nguoi_phu_trach_id': self.manager_name.id,
                    'ngay_bat_dau': self.start_date,
                    'ngay_ket_thuc': self.actual_end_date,
                })
                created_tasks.append(new_task)
                created_count += 1
            except Exception as e:
                # Log lỗi nhưng không dừng quá trình
                _logger.error(f"Lỗi khi tạo công việc '{task['ten']}' cho dự án {self.projects_id}: {str(e)}")
        


    def action_reject(self):
        """Từ chối dự án"""
        for record in self:
            if not record.rejection_reason:
                raise UserError('Vui lòng nhập lý do từ chối!')
            record.approval_state = 'rejected'

    def action_reset_draft(self):
        """Đặt lại trạng thái nháp"""
        for record in self:
            record.write({
                'approval_state': 'draft',
                'approval_signature': False,
                'approver_id': False,
                'approval_date': False,
                'rejection_reason': False,
            })

    def action_print_approval_pdf(self):
        """In báo cáo phê duyệt dự án dạng PDF"""
        self.ensure_one()
        if self.approval_state != 'approved':
            raise UserError('Chỉ có thể in báo cáo cho dự án đã được phê duyệt!')
        return self.env.ref('project_management.action_report_project_approval').report_action(self)
    
    def _auto_detect_risks(self):
        """Tự động phát hiện rủi ro cho dự án (gọi AI engine)"""
        self.ensure_one()
        
        try:
            # Lấy AI engine
            RiskAIEngine = self.env['risk.ai.engine']
            RiskAssessment = self.env['risk.assessment']
            
            # Nếu dự án đã hoàn thành hoặc bị hủy, tự động resolve tất cả rủi ro AI
            if self.status in ['completed', 'cancelled'] or self.progress >= 100:
                ai_risks = RiskAssessment.search([
                    ('project_id', '=', self.id),
                    ('is_ai_detected', '=', True),
                    ('status', 'not in', ['resolved', 'accepted'])
                ])
                if ai_risks:
                    ai_risks.write({
                        'status': 'resolved',
                        'resolved_date': fields.Datetime.now()
                    })
                    _logger.info(f"Dự án {self.projects_id} đã hoàn thành. Đã resolve {len(ai_risks)} rủi ro AI.")
                return  # Không phát hiện rủi ro mới
            
            # Xóa các rủi ro cũ đã được AI phát hiện để tránh duplicate
            # Chỉ xóa rủi ro chưa được xử lý (identified, analyzing)
            old_ai_risks = RiskAssessment.search([
                ('project_id', '=', self.id),
                ('is_ai_detected', '=', True),
                ('status', 'in', ['identified', 'analyzing'])
            ])
            if old_ai_risks:
                old_ai_risks.unlink()
                _logger.info(f"Đã xóa {len(old_ai_risks)} rủi ro AI cũ của dự án {self.projects_id}")
            
            # Phát hiện các loại rủi ro
            all_risks = []
            
            # 1. Rủi ro tiến độ
            schedule_risks = RiskAIEngine.detect_schedule_risk(self)
            all_risks.extend(schedule_risks)
            
            # 2. Rủi ro ngân sách
            budget_risks = RiskAIEngine.detect_budget_risk(self)
            all_risks.extend(budget_risks)
            
            # 3. Rủi ro nguồn lực
            resource_risks = RiskAIEngine.detect_resource_risk(self)
            all_risks.extend(resource_risks)
            
            # Nếu không có rủi ro nào được phát hiện, tạo một rủi ro mặc định cho dự án mới
            if not all_risks and not self.task_ids and not self.budget_ids:
                all_risks.append({
                    'name': 'Dự án mới thiếu thông tin',
                    'risk_type': 'scope',
                    'probability': 0.70,  # 70% = 0.70 trong Odoo
                    'impact_score': 6.0,
                    'description': f'Dự án "{self.projects_name}" vừa được tạo nhưng chưa có công việc và ngân sách. Cần bổ sung thông tin chi tiết.',
                    'root_cause': 'Dự án ở giai đoạn khởi tạo, chưa có kế hoạch chi tiết.',
                    'mitigation_plan': '1. Họp kickoff meeting\n2. Xác định scope và deliverables\n3. Lập danh sách công việc\n4. Phân bổ ngân sách\n5. Assign team members',
                    'ai_confidence': 0.85  # 85% = 0.85 trong Odoo
                })
            
            # Tạo bản ghi risk assessment cho mỗi rủi ro phát hiện
            created_risks = []
            for risk_data in all_risks:
                risk_data['project_id'] = self.id
                risk_data['is_ai_detected'] = True
                risk_data['status'] = 'identified'
                risk_data['assigned_to'] = self.manager_name.id if self.manager_name else False
                new_risk = RiskAssessment.create(risk_data)
                created_risks.append(new_risk)
            
            if created_risks:
                _logger.info(f"✓ AI đã phát hiện {len(created_risks)} rủi ro cho dự án {self.projects_id}")
                # Gửi notification cho user
                self.message_post(
                    body=f"AI đã tự động phát hiện {len(created_risks)} rủi ro tiềm ẩn. Vào menu 'AI Quản lý rủi ro' để xem chi tiết.",
                    subject="AI phát hiện rủi ro",
                    message_type='notification'
                )
            else:
                _logger.info(f"Không phát hiện rủi ro nào cho dự án {self.projects_id}")
            
        except Exception as e:
            # Không để lỗi AI làm gián đoạn việc tạo dự án
            _logger.warning(f"Không thể chạy AI phát hiện rủi ro cho dự án {self.projects_id}: {str(e)}", exc_info=True)
    
    def action_run_risk_detection(self):
        """Action button để chạy lại AI phát hiện rủi ro thủ công"""
        self.ensure_one()
        self._auto_detect_risks()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': 'AI Phát hiện rủi ro',
                'message': 'Đã quét xong! Kiểm tra menu "AI Quản lý rủi ro" để xem kết quả.',
                'type': 'success',
                'sticky': False,
            }
        }
    
    def action_get_priority_recommendations(self):
        """Action để xem các đề xuất ưu tiên từ AI"""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': f'Chi Tiết: {self.projects_name}',
            'view_type': 'form',
            'view_mode': 'form',
            'res_model': 'projects',
            'res_id': self.id,
            'target': 'current',
        }
    
    @api.model
    def action_show_all_projects_priority(self):
        """Action để xem tất cả dự án được sắp xếp theo ưu tiên AI"""
        return {
            'type': 'ir.actions.act_window',
            'name': 'Dự án - Sắp xếp theo Ưu tiên AI',
            'view_type': 'list,form',
            'view_mode': 'list,form',
            'res_model': 'projects',
            'domain': [('status', '!=', 'completed'), ('status', '!=', 'cancelled')],
            'context': {'search_default_ai_priority': True},
            'target': 'current',
        }
    
    def action_request_gemini_prioritization(self):
        """Yêu cầu Gemini AI phân tích chi tiết và đề xuất ưu tiên"""
        self.ensure_one()
        
        try:
            GeminiProvider = self.env['gemini.ai.provider']
            provider = GeminiProvider.get_provider()
            
            if not provider or not provider.is_active:
                return {
                    'type': 'ir.actions.client',
                    'tag': 'display_notification',
                    'params': {
                        'title': 'Lỗi AI',
                        'message': 'Gemini AI chưa được cấu hình. Vui lòng cấu hình trong Cài đặt Gemini AI.',
                        'type': 'warning',
                    }
                }
            
            # Chuẩn bị dữ liệu cho Gemini
            project_data = {
                'name': self.projects_name,
                'code': self.projects_id,
                'start_date': str(self.start_date) if self.start_date else 'N/A',
                'end_date': str(self.actual_end_date) if self.actual_end_date else 'N/A',
                'progress': f"{self.progress:.1f}%",
                'status': self.status,
                'priority': self.priority,
                'task_count': len(self.task_ids),
                'completed_tasks': len(self.task_ids.filtered(lambda t: t.trang_thai == 'hoan_thanh')),
            }
            
            # Gọi Gemini AI
            analysis = provider.analyze_project_priority(project_data)
            
            # Cập nhật thời gian cập nhật cuối cùng
            self.write({'ai_last_updated': fields.Datetime.now()})
            
            # Hiển thị kết quả
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': 'Phân tích ưu tiên từ Gemini AI',
                    'message': analysis or 'AI đã hoàn thành phân tích. Kiểm tra điểm ưu tiên AI trên form dự án.',
                    'type': 'success',
                    'sticky': True,
                }
            }
            
        except Exception as e:
            _logger.error(f"Lỗi khi gọi Gemini AI cho dự án {self.projects_id}: {str(e)}")
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': 'Lỗi AI',
                    'message': f'Lỗi: {str(e)}',
                    'type': 'danger',
                }
            }

